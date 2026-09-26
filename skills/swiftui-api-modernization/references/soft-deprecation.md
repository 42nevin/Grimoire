# Handling Soft-Deprecated APIs

This file covers *how to behave* when you encounter soft-deprecated SwiftUI APIs. For the actual list of deprecated-to-modern transitions, see `references/latest-apis.md`.

## What "soft-deprecated" means

A soft-deprecated API is marked deprecated in the SDK headers but with a placeholder deprecation version (`100000.0`) that suppresses compiler warnings. It still compiles and works correctly — it just signals that the API shouldn't be used in new code. Examples include `NavigationView` (use `NavigationStack` / `NavigationSplitView`), `ActionSheet` / `Alert` (use the `.confirmationDialog` / `.alert` modifiers), `MagnificationGesture` (renamed `MagnifyGesture`), and `PresentationMode` (use `\.dismiss`).

Because these still work, treat them as **informational**, not urgent.

## Scoping rule — read this first

All soft-deprecation guidance is scoped to the code the user explicitly asked to modernize, or to an API deprecation directly blocking the requested task. If a file contains several views and the modernization scope touches only one, the other views are out of scope.

- Only discuss APIs in the requested modernization scope or the directly blocking API.
- Do not mention, flag, or offer to migrate soft-deprecated APIs in code you weren't asked to change — including trailing "while I'm here, want me to migrate `OtherView`?" questions.
- A generic request for observations does not require an unrelated migration scan.
  Follow an explicit user request to broaden the review; this reference does not
  override the user's scope.

Mentioning soft-deprecated APIs in untouched code creates noise, distracts from the task, and pressures the user into unrelated work.

## When generating new code

Never introduce a new usage of a soft-deprecated API. If you're unsure whether an API is soft-deprecated, check the relevant entry in [Latest APIs](latest-apis.md) and verify the installed SDK or current Apple documentation before recommending a migration.

## When asked to modernize or review API currency

Point out soft-deprecated APIs in the code under review and suggest the modern replacement. Keep the tone informational — these still compile and run, so frame migration as an improvement, not a bug fix.

## When asked to add a feature or fix a bug

If the view you're editing already uses a soft-deprecated API, **keep it as-is** in an unrelated feature or bug-fix change. Don't silently swap `NavigationView` for `NavigationStack` while adding a search bar — that produces unexpected diffs, risks regressions (state resets, navigation behavior changes), and makes the change harder to review. Discuss or migrate it only when the user separately requests modernization or the deprecation directly blocks the task.

If a *different* view in the same file uses a soft-deprecated API, ignore it entirely (see the scoping rule).

## General guidance

- Never introduce new usages of soft-deprecated APIs in code written from scratch.
- Don't proactively scan a codebase for soft-deprecated APIs outside the requested modernization scope.
- Migrations are real edits with behavioral risk; they belong in their own focused change, not bundled into unrelated work.
