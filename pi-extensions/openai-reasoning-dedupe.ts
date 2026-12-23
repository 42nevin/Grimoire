import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const REASONING_FIELDS = ["reasoning_content", "reasoning", "reasoning_text"] as const;
type ReasoningField = (typeof REASONING_FIELDS)[number];

const MAX_TRACKED_STREAMS = 32;
const MIN_CUMULATIVE_PREFIX_CHARS = 16;
const MIN_REPEAT_BLOCK_CHARS = 24;
const FALLBACK_STREAM_KEY = "__openai_completions_fallback__";

export interface StreamDedupeState {
	seenRaw: string;
	seenNorm: string;
	seenBlocks: Set<string>;
	hasOutput: boolean;
}

export interface DedupeTracker {
	streams: Map<string, StreamDedupeState>;
	activeAssistantState: StreamDedupeState | null;
	beginAssistantMessage(): void;
	endAssistantMessage(): void;
	resetFallback(): void;
}

function createEmptyState(): StreamDedupeState {
	return {
		seenRaw: "",
		seenNorm: "",
		seenBlocks: new Set<string>(),
		hasOutput: false,
	};
}

export function createDedupeTracker(): DedupeTracker {
	const streams = new Map<string, StreamDedupeState>();
	const tracker: DedupeTracker = {
		streams,
		activeAssistantState: null,
		beginAssistantMessage() {
			tracker.activeAssistantState = createEmptyState();
			streams.delete(FALLBACK_STREAM_KEY);
		},
		endAssistantMessage() {
			tracker.activeAssistantState = null;
			streams.delete(FALLBACK_STREAM_KEY);
		},
		resetFallback() {
			streams.delete(FALLBACK_STREAM_KEY);
		},
	};
	return tracker;
}

function normalizeWhitespace(value: string): string {
	return value.replace(/\s+/g, " ").trim();
}

function getOrCreateState(tracker: DedupeTracker, streamKey: string): StreamDedupeState {
	if (tracker.activeAssistantState) {
		return tracker.activeAssistantState;
	}
	const existing = tracker.streams.get(streamKey);
	if (existing) {
		return existing;
	}
	if (tracker.streams.size >= MAX_TRACKED_STREAMS) {
		const oldestKey = tracker.streams.keys().next().value;
		if (oldestKey !== undefined) {
			tracker.streams.delete(oldestKey);
		}
	}
	const created = createEmptyState();
	tracker.streams.set(streamKey, created);
	return created;
}

function clearAllReasoningFields(delta: Record<string, unknown>): void {
	for (const field of REASONING_FIELDS) {
		if (field in delta) {
			delete delta[field];
		}
	}
}

function findPrimaryReasoningField(delta: Record<string, unknown>): ReasoningField | null {
	for (const field of REASONING_FIELDS) {
		const value = delta[field];
		if (typeof value === "string" && value.length > 0) {
			return field;
		}
	}
	return null;
}

/**
 * Mutates an OpenAI Chat Completions chunk in place before Pi's openai-completions
 * parser consumes `choice.delta`.
 *
 * Prevents two upstream proxy/model defects without affecting normal token-by-token
 * reasoning or replay metadata (`reasoning_opaque`, `reasoning_details`):
 *   1. Suppresses late/interleaved reasoning deltas once visible `content` or
 *      `tool_calls` output has started for the same completion `chunk.id`.
 *   2. Deduplicates exact repeated summary blocks and cumulative reasoning snapshots
 *      emitted before output starts.
 */
export function dedupeOpenAICompletionsChunk(
	chunk: unknown,
	tracker: DedupeTracker,
): { action: "noop" | "kept" | "trimmed" | "suppressed" } {
	if (!chunk || typeof chunk !== "object") {
		return { action: "noop" };
	}

	const record = chunk as Record<string, unknown>;
	const choices = record.choices;
	if (!Array.isArray(choices) || choices.length === 0) {
		return { action: "noop" };
	}

	const choice = choices[0];
	if (!choice || typeof choice !== "object") {
		return { action: "noop" };
	}

	const choiceObj = choice as Record<string, unknown>;
	const delta = choiceObj.delta;
	if (!delta || typeof delta !== "object") {
		return { action: "noop" };
	}

	const rawId = record.id;
	const streamKey = typeof rawId === "string" && rawId.length > 0 ? rawId : FALLBACK_STREAM_KEY;
	const deltaRecord = delta as Record<string, unknown>;
	const state = getOrCreateState(tracker, streamKey);

	let action: "noop" | "kept" | "trimmed" | "suppressed" = "noop";
	const primaryField = findPrimaryReasoningField(deltaRecord);

	if (primaryField !== null) {
		const rawValue = deltaRecord[primaryField] as string;

		if (state.hasOutput) {
			// Visible text or tool calls already started for this completion:
			// suppress any late/interleaved reasoning so downstream renderers
			// do not split Markdown mid-word into alternating thinking/text blocks.
			clearAllReasoningFields(deltaRecord);
			action = "suppressed";
		} else {
			const normValue = normalizeWhitespace(rawValue);
			const trimmedSeenRaw = state.seenRaw.trimStart();
			const trimmedRawValue = rawValue.trimStart();

			if (
				normValue.length >= MIN_REPEAT_BLOCK_CHARS &&
				(state.seenBlocks.has(normValue) ||
					(state.seenNorm.length >= MIN_REPEAT_BLOCK_CHARS && state.seenNorm.includes(normValue)))
			) {
				// Exact repeated reasoning summary block before text starts.
				clearAllReasoningFields(deltaRecord);
				action = "suppressed";
			} else if (
				state.seenRaw.trim().length >= MIN_CUMULATIVE_PREFIX_CHARS &&
				rawValue.startsWith(state.seenRaw)
			) {
				// Cumulative snapshot with identical raw prefix: emit only the new suffix.
				const suffix = rawValue.slice(state.seenRaw.length);
				clearAllReasoningFields(deltaRecord);
				if (suffix.length > 0) {
					deltaRecord[primaryField] = suffix;
					state.seenRaw = rawValue;
					state.seenNorm = normalizeWhitespace(state.seenRaw);
					if (normValue.length >= MIN_REPEAT_BLOCK_CHARS) {
						state.seenBlocks.add(normValue);
					}
					action = "trimmed";
				} else {
					action = "suppressed";
				}
			} else if (
				trimmedSeenRaw.length >= MIN_CUMULATIVE_PREFIX_CHARS &&
				trimmedRawValue.startsWith(trimmedSeenRaw)
			) {
				// Cumulative snapshot with altered leading whitespace/newlines.
				const suffix = trimmedRawValue.slice(trimmedSeenRaw.length);
				clearAllReasoningFields(deltaRecord);
				if (suffix.length > 0) {
					deltaRecord[primaryField] = suffix;
					state.seenRaw += suffix;
					state.seenNorm = normalizeWhitespace(state.seenRaw);
					if (normValue.length >= MIN_REPEAT_BLOCK_CHARS) {
						state.seenBlocks.add(normValue);
					}
					action = "trimmed";
				} else {
					action = "suppressed";
				}
			} else {
				// Normal incremental reasoning token or first summary block: keep verbatim.
				state.seenRaw += rawValue;
				state.seenNorm = normalizeWhitespace(state.seenRaw);
				if (normValue.length >= MIN_REPEAT_BLOCK_CHARS) {
					state.seenBlocks.add(normValue);
				}
				action = "kept";
			}
		}
	}

	// Mark output started only after processing reasoning on this same chunk, matching
	// Pi's openai-completions parser order (reasoning before content/tool_calls).
	const incomingContent = typeof deltaRecord.content === "string" ? deltaRecord.content : "";
	const toolCalls = deltaRecord.tool_calls;
	const hasToolCalls = Array.isArray(toolCalls) && toolCalls.length > 0;
	if (incomingContent.length > 0 || hasToolCalls) {
		state.hasOutput = true;
	}

	return { action };
}

// Optional compatibility shim. Retire when representative streams no longer
// repeat or interleave summaries, or the host no longer passes mutable deltas.
export default function openaiReasoningDedupeExtension(pi: ExtensionAPI) {
	const tracker = createDedupeTracker();

	pi.on("message_start", (event) => {
		if (event?.message?.role === "assistant") {
			tracker.beginAssistantMessage();
		} else {
			tracker.resetFallback();
		}
	});

	pi.on("message_end", (event) => {
		if (event?.message?.role === "assistant") {
			tracker.endAssistantMessage();
		}
	});

	pi.on("agent_end", () => {
		tracker.endAssistantMessage();
	});

	pi.on("provider_stream_event", (event) => {
		if (event.api !== "openai-completions") {
			return;
		}
		dedupeOpenAICompletionsChunk(event.data, tracker);
	});
}
