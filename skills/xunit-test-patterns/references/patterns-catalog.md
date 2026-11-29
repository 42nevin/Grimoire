# xUnit Test Patterns and Refactorings Catalog

Distilled from Chapters 18-27, the Preface refactoring walkthrough, and Appendixes A-B of Gerard Meszaros's *xUnit Test Patterns: Refactoring Test Code*. Use this catalog for pattern selection, problem-oriented lookup, and step-by-step test refactoring.

## 1. Problem-to-Pattern Quick Index

Use this index to map a specific testing design question directly to its primary pattern and escape hatches:

- **How do we structure an individual test's logic?** -> `Four-Phase Test`, `Simple Success Test`, `Expected Exception Test`, `Constructor Test`, `Guard Assertion`, `Assertion Message`, `Unfinished Test Assertion`
- **Which test fixture strategy should we use?** -> Default to `Transient Fresh Fixture` + `Minimal Fixture`. Use `Immutable Shared Fixture` only when read-only reference data is prohibitively slow and cannot be faked (avoid mutable `Shared Fixture` and bloated `Standard Fixture`).
- **How do we build a Fresh Fixture without duplicating code?** -> Use `Delegated Setup` + `Creation Method` (`Anonymous`, `Parameterized`, `Named State Reaching`) when tests vary pre-conditions; use `Implicit Setup` + `Testcase Class per Fixture` when every test in the class shares identical pre-conditions; use `In-line Setup` only for 1-3 trivial lines.
- **How do we choose data values in tests?** -> Use `Derived Value` to show input-to-output formulas; `One Bad Attribute` for single-field validation tests; `Distinct Generated Value` for unique keys; `Literal Value` / `Symbolic Constant` for explicit business constants; `Dummy Object` for unused mandatory parameters.
- **How do we make tests self-checking?** -> Default to `State Verification` with `Expected Object` or built-in `Assertion Methods`; use `Custom Assertion` / `Domain Assertion` / `Verification Method` for domain-specific equality or collections; `Delta Assertion` for shared stores; `Behavior Verification` (`Test Spy` or `Mock Object`) when outgoing calls are the required observable behavior.
- **How do we isolate the SUT from slow, unavailable, or erratic collaborators (DOCs)?** -> Use `Test Stub` (`Responder` / `Saboteur`) to control indirect inputs; `Test Spy` to record indirect outputs for post-exercise assertions; `Mock Object` to verify expected interaction specifications inline; `Fake Object` (`Fake Database`) for fast, stateful in-memory replacements.
- **How do we design or retrofit production code so dependencies are replaceable and testable?** -> Use `Dependency Injection` (`Constructor`, `Setter`, `Parameter`) or `Dependency Lookup` (`Service Locator`, `Object Factory`) for clean seams; `Humble Object` (`Humble Dialog`, `Humble Executable`, `Humble Transaction Controller`) to extract logic from hard-to-test frameworks; `Test-Specific Subclass` for legacy code; `Test Hook` only as a temporary last resort.
- **How do we tear down persistent fixtures safely?** -> Rely on `Garbage-Collected Teardown` for in-memory fixtures; prefer `Transaction Rollback Teardown` or `Automated Teardown` (object registry) for databases, or `Table Truncation Teardown` inside an isolated `Database Sandbox`.
- **How do we organize growing test suites and reusable test logic?** -> Structure classes via `Testcase Class per Class`, `per Feature`, or `per Fixture`; consolidate data variations into `Parameterized Test` (`Tabular Test`) or `Data-Driven Test`; host utilities on domain `Test Helpers` (`Object Mother`) rather than deep `Testcase Superclasses`; group fast vs. slow runs via `Named Test Suite` / `Subset Suite` / `Test Selection`.

---

## 2. Authoritative Test Doubles Matrix

Meszaros's canonical taxonomy of Test Doubles (adopted by Martin Fowler in *Mocks Aren't Stubs*):

| Pattern | Primary Purpose | Has Working Logic? | Injects Indirect Inputs? | Handles Indirect Outputs? | Configured by Test at Runtime? | Typical Scenarios |
| --- | --- | --- | --- | --- | --- | --- |
| **Dummy Object** | Satisfy parameter or attribute signatures | No (throws if called) | No | No | No | `Invoice(Customer)` requires a non-null `Customer`, but `addItemQuantity` never touches it |
| **Test Stub** | Feed controlled indirect inputs into the SUT | Canned return or throw | **Yes (core role)** | No (ignores calls) | Optional (hard-coded or configurable) | **Responder**: return `00:00` to test midnight formatting; **Saboteur**: throw timeout error to test recovery; **Entity Chain Snipping**: stub leaf value without building deep object graph |
| **Test Spy** | Capture indirect outputs for later assertions | Records calls + optional stub return | Optional | **Yes (asserted later in test)** | Only if stub returns are needed | Assert `removeFlight()` logged user, date, and action code; verify async/threaded callbacks where exceptions cannot propagate |
| **Mock Object** | Verify outgoing calls against preloaded expectations | Expectation matching + optional stub return | Optional | **Yes (self-verifying on call & teardown)** | **Yes (expected methods, args, counts)** | Outside-in (need-driven) interface discovery; verifying command dispatch with no state return |
| **Fake Object** | Provide a fast, lightweight working substitute | **Yes (simplified real behavior)** | No (self-consistent state) | No (verified via front-door state) | No (used like the real DOC) | **Fake Database**: in-memory hash-table DAO making suites 50x faster without coupling tests to SQL call counts |

### Test Double Construction Styles

- **Configurable Test Double**: Reusable double configured during Fixture Setup via setter methods (*Configuration Interface*), fluent builders, or record-then-replay *Configuration Mode*. Keeps indirect inputs and expected outputs visible inside the Test Method, preventing *Mystery Guest*.
- **Hard-Coded Test Double**: Purpose-built for a single test or class with canned values. Key implementation variants:
  - **Inner Test Double**: Anonymous inner class, lambda, or closure defined directly inside the Test Method so canned values stay visible inline.
  - **Self Shunt (Loopback)**: The Testcase Class itself implements the DOC interface and passes `this` to the SUT.
  - **Pseudo-Object**: A base class implementing every method of a wide interface to throw an `UnsupportedOperationException`; tests subclass it and override only the single method expected to be called.

---

## 3. Complete Catalog of All 68 Patterns by Chapter

### (1) Test Strategy Patterns (Chapter 18)

- **Recorded Test**: Automate regression tests by recording manual UI or API interactions and playing them back. High risk of *Fragile Test* (*Interface Sensitivity*) unless refactored into reusable action words (*Refactored Recorded Test*).
- **Scripted Test**: Hand-code test scripts in a programming language (the xUnit norm) to enable test-first development and maintainable verification.
- **Data-Driven Test**: Store test inputs and expected outputs in external tables, CSVs, XML files, or Fit documents executed by a generic interpreter.
- **Test Automation Framework**: Use a shared framework (JUnit, pytest, Vitest, NUnit, Go `testing`, Fit) that supplies test discovery, execution, assertions, and reporting.
- **Minimal Fixture**: Construct the smallest, simplest fixture possible for each test to maximize *Tests as Documentation* and execution speed.
- **Standard Fixture**: Reuse the same upfront fixture design across many tests (watch for *General Fixture* and *Fragile Fixture* decay).
- **Fresh Fixture**: Construct a brand-new fixture instance for every single test run (*Transient* in memory or *Persistent* with teardown) to prevent *Interacting Tests*.
- **Shared Fixture**: Reuse the same fixture instance across tests. Strongly prefer the **Immutable Shared Fixture** variation (read-only shared reference data paired with per-test *Fresh Fixtures* for anything mutated).
- **Back Door Manipulation**: Set up pre-test state (*Back Door Setup*), verify post-test state (*Back Door Verification*), or clean up (*Back Door Teardown*) by accessing a data store or DOC directly rather than going through the SUT's public API.
- **Layer Test**: Test each architectural layer (Presentation, Service/Business, Persistence) independently. **Subcutaneous Test** bypasses the UI to test end-to-end application workflows directly against a synchronous Service Facade.

### (2) xUnit Basics Patterns (Chapter 19)

- **Test Method**: Encode each single-condition test as a method on a Testcase Class (*Simple Success Test*, *Expected Exception Test*, *Constructor Test*, *Dependency Initialization Test*).
- **Four-Phase Test**: Structure every test sequentially into Setup, Exercise, Verify, and Teardown.
- **Assertion Method**: Evaluate expected outcomes via built-in *Equality Assertions*, *Fuzzy Equality Assertions* (float tolerances or XML masks), *Stated Outcome Assertions* (`assertTrue`, `assertNotNull`), *Expected Exception Assertions*, or *Single-Outcome Assertions* (`fail`).
- **Assertion Message**: Pass descriptive failure context (*Assertion-Identifying*, *Expectation-Describing*, or *Argument-Describing Message*) to eliminate *Assertion Roulette*.
- **Testcase Class / Testcase Object / Test Suite Object / Test Runner**: Core xUnit runtime architecture. Most xUnit frameworks instantiate a fresh *Testcase Object* per *Test Method* so instance fields do not leak across tests (note exceptions like NUnit 2.x or TestNG default instance reuse).
- **Test Discovery / Test Enumeration / Test Selection**: Rely on automatic *Test Discovery* (naming conventions or annotations) over manual *Test Enumeration* to prevent *Lost Tests*, and use *Test Selection* (tags, categories, traits) to run dynamic subsets.

### (3) Fixture Setup Patterns (Chapter 20)

- **In-line Setup**: Construct fixture objects directly inside the Test Method body (keep under a few lines).
- **Delegated Setup**: Call helper methods from inside the Test Method to build a Fresh Fixture cleanly without obscuring pre-conditions.
- **Creation Method**: Hide object-construction mechanics and irrelevant mandatory parameters behind intent-revealing factory methods:
  - *Anonymous Creation Method*: Supplies defaulted attributes and unique keys (`createAnonymousCustomer()`).
  - *Parameterized Creation Method*: Accepts only attributes relevant to the test outcome (`createCustomerWithDiscount(30)`).
  - *Named State Reaching Method*: Returns an entity transitioned into a specific lifecycle state (`createScheduledFlight()`).
  - *Attachment Method*: Connects child or related objects to an existing fixture object.
- **Implicit Setup**: Build a Fresh Fixture common to all tests in a Testcase Class inside `setUp` / `beforeEach`.
- **Prebuilt Fixture / Lazy Setup / Suite Fixture Setup / Setup Decorator / Chained Tests**: Shared Fixture construction mechanisms. `Suite Fixture Setup` (`@BeforeAll` / `beforeAll`) brackets a single class with one-time setup and teardown; `Setup Decorator` wraps an entire suite. **Avoid `Chained Tests`**, which rely on prior tests' leftover state and cause cascading failures and *Lonely Tests*.

### (4) Result Verification Patterns (Chapter 21)

- **State Verification**: Inspect the post-exercise state of the SUT and returned objects (*Procedural State Verification* field-by-field vs. *Expected Object / Expected State Specification* whole-object comparison).
- **Behavior Verification**: Capture and verify outgoing calls to DOCs (*Procedural Behavior Verification* with a Spy vs. *Expected Behavior Specification* with a Mock).
- **Custom Assertion**: Encapsulate test-specific equality, collection inspection, or domain rules behind declarative `assertXxx` methods (*Custom Equality Assertion*, *Object Attribute Equality Assertion*, *Domain Assertion*, *Diagnostic Assertion*, and SUT-querying *Verification Method*). Verify non-trivial custom assertions with *Custom Assertion Tests*.
- **Delta Assertion**: Snapshot pre-exercise state and assert the expected delta after exercising the SUT.
- **Guard Assertion**: Replace conditional `if` guards in tests with assertions that halt execution cleanly when prerequisites fail.
- **Unfinished Test Assertion**: Fail incomplete test skeletons explicitly (`fail("Unfinished Test")`).

### (5) Fixture Teardown Patterns (Chapter 22)

- **Garbage-Collected Teardown**: Let language memory management reclaim transient objects referenced only by local or per-test instance variables (zero teardown code).
- **Automated Teardown**: Register every persistent object inside Creation Methods into a `TestObjectRegistry`, then iterate over the registry in `tearDown`, catching exceptions per item so an early deletion error never aborts cleanup of remaining resources.
- **Implicit Teardown**: Place shared cleanup logic in `tearDown` / `afterEach`, using *Teardown Guard Clauses* for optional resources.
- **In-line Teardown**: Clean up test-specific persistent resources in a `try/finally` block at the end of a Test Method (fragile when cleaning multiple resources; prefer *Automated Teardown*).

### (6) Test Double Patterns (Chapter 23)

Includes **Test Double**, **Test Stub**, **Test Spy**, **Mock Object**, **Fake Object**, **Configurable Test Double**, **Hard-Coded Test Double**, and **Test-Specific Subclass** (exposing private state via *State-Exposing Subclass*, exposing protected helpers via *Behavior-Exposing Subclass*, stubbing self-calls via *Behavior-Modifying Subclass*, or overriding a *Substituted Singleton*).

### (7) Test Organization Patterns (Chapter 24)

- **Testcase Class per Class**: Place all Test Methods for one SUT class onto one Testcase Class (default starting point).
- **Testcase Class per Feature**: Split large Testcase Classes by SUT method, feature, or user story so all scenarios for one capability sit together.
- **Testcase Class per Fixture**: Group Test Methods that share identical pre-conditions into dedicated classes using `Implicit Setup`, yielding concise 2-3 line tests ideal for state machines and BDD-style specs.
- **Parameterized Test**: Encapsulate a full Four-Phase Test lifecycle into a parameterized helper method (*Tabular / Row Test*, *Loop-Driven Test*; prefer native framework parameterized runners so each row reports pass/fail independently).
- **Test Utility Method / Testcase Superclass / Test Helper**: Encapsulate Creation, Finder, SUT API Encapsulation, and Custom Assertion methods. Prefer domain-scoped **Test Helpers** (and **Object Mothers**) over a monolithic **Testcase Superclass**.
- **Named Test Suite**: Define `AllTests Suite`, fast in-memory vs. slow DB `Subset Suites`, `Smoke Test Suites`, and `Single Test Suites`.

### (8) Database, Design-for-Testability, and Value Patterns (Chapters 25-27)

- **Database Patterns**: `Database Sandbox` (*Dedicated Database Sandbox*, *DB Schema per Test Runner*, *Database Partitioning Scheme*), `Stored Procedure Test` (*In-Database* vs. *Remoted*), `Table Truncation Teardown` (including pre-test *Lazy Teardown*), `Transaction Rollback Teardown`.
- **Design-for-Testability Patterns**: `Dependency Injection` (*Constructor*, *Setter*, *Parameter*), `Dependency Lookup` (*Service Locator*, *Object Factory*), `Humble Object` (*Humble Dialog*, *Humble Executable*, *Humble Transaction Controller*, *Humble Container Adapter*), `Test Hook`.
- **Value Patterns**: `Literal Value` (*Symbolic Constant*, *Self-Describing Value*), `Derived Value` (*Derived Input*, *Derived Expectation*, *One Bad Attribute*), `Generated Value` (*Distinct*, *Related*, *Random*), `Dummy Object`.

---

## 4. Six Canonical Test Refactorings (Appendix A)

1. **Extract Testable Component (Sprout Class)**: Extract business logic from a hard-to-instantiate UI widget, thread, or transactional wrapper into a synchronous, framework-independent class, leaving behind a thin *Humble Object*.
2. **In-line Resource**: Move the contents of an unseen external test file directly into string literals or builders inside the test (feeding a *Test Stub* or temp writer) to banish *Mystery Guest*.
3. **Setup External Resource**: Have the test explicitly create required external files or directories during Setup and remove them during Teardown to eliminate *Resource Optimism*.
4. **Make Resource Unique**: Embed a *Distinct Generated Value* (sequence, test name, or machine/run prefix) into persistent keys and filenames to prevent *Unrepeatable Tests* and *Test Run Wars*.
5. **Minimize Data (Reduce Data)**: Incrementally strip unused objects and attributes out of a bloated *General Fixture* until only a *Minimal Fixture* remains.
6. **Replace Dependency with Test Double**: Introduce an interface and a *Dependency Injection* or *Dependency Lookup* seam on the SUT, then install the appropriate Stub, Spy, Mock, or Fake during Fixture Setup.

---

## 5. Cross-Language xUnit Framework Mapping

| xUnit Concept | Java (JUnit 5) | Python (pytest) | TS/JS (Vitest / Jest) | C# (NUnit / xUnit.net) | Go (`testing`) |
| --- | --- | --- | --- | --- | --- |
| **Test Method** | `@Test` method | `def test_*():` | `test()` / `it()` | `[Test]` / `[Fact]` | `func TestXxx(t *testing.T)` |
| **Implicit Setup** | `@BeforeEach` | `@pytest.fixture` (function scope) | `beforeEach()` | `[SetUp]` / Constructor | Per-test setup helper |
| **Implicit Teardown** | `@AfterEach` | Code after `yield` in fixture | `afterEach()` | `[TearDown]` / `IDisposable` | `t.Cleanup(func() {...})` |
| **Suite Fixture Setup** | `@BeforeAll` | `@pytest.fixture(scope="module")` | `beforeAll()` | `[OneTimeSetUp]` / `IClassFixture` | `TestMain(m *testing.M)` |
| **Expected Exception** | `assertThrows(Ex.class, () -> ...)` | `with pytest.raises(Ex):` | `expect(() => ...).toThrow(Ex)` | `Assert.Throws<Ex>(() => ...)` | Assert returned `err != nil` |
| **Parameterized Test** | `@ParameterizedTest` + `@CsvSource` | `@pytest.mark.parametrize` | `test.each([...])` | `[TestCase(...)]` / `[Theory]` | Table-driven `t.Run(...)` |
| **Test Selection** | `@Tag("fast")` | `@pytest.mark.slow` | `test.skipIf` / file globs | `[Category("Fast")]` / `[Trait]` | `-short` (`testing.Short()`) |

---

## 6. End-to-End Test Refactoring Walkthrough (Before vs. After)

### Before: Complex, Obscure, and Fragile Test (35+ statements)

Suffers from *Obscure Test* (*Irrelevant Information* in addresses and names), *Hard-Coded Test Data* (magic `69.96` and fixed DB keys `99`/`88` causing unique-constraint failures on repeat runs), *Conditional Test Logic* (`if/else` around assertions), and broken *In-line Teardown* (if `deleteObject(invoice)` throws, the remaining four objects leak):

```java
public void testAddItemQuantity_severalQuantity_v1() {
    Address billingAddress = null;
    Address shippingAddress = null;
    Customer customer = null;
    Product product = null;
    Invoice invoice = null;
    try {
        // Set up fixture (Irrelevant Information + Hard-Coded DB Keys)
        billingAddress = new Address("1222 1st St SW", "Calgary", "AB", "T2N 2V2", "CA");
        shippingAddress = new Address("1333 1st St SW", "Calgary", "AB", "T2N 2V2", "CA");
        customer = new Customer(99, "John", "Doe", new BigDecimal("30"), billingAddress, shippingAddress);
        product = new Product(88, "SomeWidget", new BigDecimal("19.99"));
        invoice = new Invoice(customer);

        // Exercise SUT
        invoice.addItemQuantity(product, 5);

        // Verify outcome (Conditional Test Logic + Procedural Field Assertions)
        List lineItems = invoice.getLineItems();
        if (lineItems.size() == 1) {
            LineItem actItem = (LineItem) lineItems.get(0);
            assertEquals("inv", invoice, actItem.getInv());
            assertEquals("prod", product, actItem.getProd());
            assertEquals("quant", 5, actItem.getQuantity());
            assertEquals("discount", new BigDecimal("30"), actItem.getPercentDiscount());
            assertEquals("unit price", new BigDecimal("19.99"), actItem.getUnitPrice());
            assertEquals("extended", new BigDecimal("69.96"), actItem.getExtendedPrice());
        } else {
            assertTrue("Invoice should have 1 item", false);
        }
    } finally {
        // Flawed Multi-Resource Teardown: first exception aborts remaining deletes
        deleteObject(invoice);
        deleteObject(product);
        deleteObject(customer);
        deleteObject(billingAddress);
        deleteObject(shippingAddress);
    }
}
```

### After: Clean, Expressive Four-Phase Test (6 core statements)

Refactored using **Parameterized & Anonymous Creation Methods** (hiding irrelevant addresses, generating unique keys, and registering objects for **Automated Teardown**), **Symbolic Constants**, **Derived Values** (documenting the discount formula), **Expected Object**, and a **Custom Assertion** backed by a **Guard Assertion**:

```java
public void testAddItemQuantity_severalQuantity_clean() {
    // 1. Fixture Setup (exposes only outcome-relevant inputs; auto-registers cleanup)
    final int QUANTITY = 5;
    final BigDecimal UNIT_PRICE = new BigDecimal("19.99");
    final BigDecimal CUST_DISCOUNT_PC = new BigDecimal("30");
    Customer customer = createACustomerWithDiscount(CUST_DISCOUNT_PC);
    Product product = createAProductWithPrice(UNIT_PRICE);
    Invoice invoice = createInvoice(customer);

    // 2. Exercise SUT
    invoice.addItemQuantity(product, QUANTITY);

    // 3. Verify Outcome (Derived Value + Expected Object + Custom Assertion)
    final BigDecimal BASE_PRICE = UNIT_PRICE.multiply(new BigDecimal(QUANTITY));
    final BigDecimal EXTENDED_PRICE = BASE_PRICE.subtract(
        BASE_PRICE.multiply(CUST_DISCOUNT_PC.movePointLeft(2))
    );
    LineItem expected = createExpectedLineItem(
        invoice, product, QUANTITY, CUST_DISCOUNT_PC, EXTENDED_PRICE
    );
    assertContainsExactlyOneLineItem(invoice, expected);

    // 4. Teardown: handled automatically by Automated Teardown in base tearDown()
}
```
