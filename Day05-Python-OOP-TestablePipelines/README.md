# Day 05 — Python for Data Engineering: OOP Patterns + Testable Pipelines

Second half of Phase 1.2 from your roadmap. You already know classes from software work. This day is about which OOP patterns pay off in pipelines, which don't, and how to structure a pipeline so you can test it without a database or cloud account.

Time budget: ~50 min read, plus exercises. Setup: `pip install pandas pytest` (Colab works too).

---

## 1. The problem: a script that can't be tested

```python
import pandas as pd

df = pd.read_csv('/data/prod/trips.csv')
df = df.drop_duplicates(subset='trip_id')
df = df[df['fare_amount'] >= 0]
df.to_csv('/data/prod/trips_clean.csv', index=False)
```

It works, but:
- To test the dedupe logic, you need the real file at the real path.
- Importing the file runs the job.
- Changing the source from CSV to an API means editing the same code that holds the business rules.

**Root cause:** I/O (reading, writing) and logic (cleaning rules) are mixed together. Everything below separates them.

## 2. The most important rule: keep transforms as pure functions

A **pure function** depends only on its arguments, and changes nothing outside itself: no file reads, no globals, no editing the input DataFrame.

```python
def clean_trips(df, min_fare):
    out = df.drop_duplicates(subset='trip_id')
    return out[out['fare_amount'] >= min_fare].reset_index(drop=True)
```

Now a test is: build a 4-row DataFrame, call the function, check the result.

**When to use a class vs a function:**

| Use | When | Example |
|---|---|---|
| Function | Input in, output out, nothing to remember | `clean_trips`, `validate` |
| Class | Holds config or a connection, or has swappable versions | `CsvExtractor`, `BigQueryLoader` |
| Dataclass | Groups related values | `PipelineConfig` |

A class with only `__init__` and one method that never uses `self` should be a function. Saying that in an interview shows judgment.

## 3. Four patterns worth knowing

### Dataclass for config
Groups settings in one typed object and rejects bad values at startup, not 40 minutes into a run. `frozen=True` stops code from reassigning fields mid-run.

### Abstract base class (ABC) as a contract
`Extractor` says "every source must have `extract()`". A subclass that forgets it fails with `TypeError` when you create the object, not later when the pipeline calls it.

### Dependency injection
Big name, simple idea: **pass in what a class needs, don't create it inside.**

```python
# hard to test: always hits the real file
class TripPipeline:
    def __init__(self):
        self.extractor = CsvExtractor('/data/prod/trips.csv')

# easy to test: caller decides, so a test can pass a fake
class TripPipeline:
    def __init__(self, extractor):
        self.extractor = extractor
```

### Composition over inheritance
`TripPipeline` **has** an extractor and a loader. It doesn't inherit from them. With inheritance, 3 sources and 3 targets push you towards 9 classes (`CsvToBigQueryPipeline`, ...). With composition you write 3 + 3 and combine them freely.

## 4. Full example: `pipeline.py`

```python
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass

import pandas as pd

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PipelineConfig:
    source_path: str
    target_path: str
    min_fare: float = 0.0
    
    # called just after __init__ end but dataclass is already manage __init__ therefore put this 
    def __post_init__(self):
        if self.min_fare < 0:
            raise ValueError(f"min_fare must be >= 0, got {self.min_fare}")


class Extractor(ABC):
    @abstractmethod
    def extract(self) -> pd.DataFrame: ...


class Loader(ABC):
    @abstractmethod
    def load(self, df: pd.DataFrame) -> None: ...


class CsvExtractor(Extractor):
    def __init__(self, path: str):
        self.path = path

    def extract(self) -> pd.DataFrame:
        return pd.read_csv(self.path)


class CsvLoader(Loader):
    def __init__(self, path: str):
        self.path = path

    def load(self, df: pd.DataFrame) -> None:
        df.to_csv(self.path, index=False)


REQUIRED_COLUMNS = {"trip_id", "vendor_id", "fare_amount"}


def validate(df: pd.DataFrame) -> pd.DataFrame:
    missing = REQUIRED_COLUMNS - set(df.columns)
    if missing:
        raise ValueError(f"missing columns: {sorted(missing)}")
    return df


def clean_trips(df: pd.DataFrame, min_fare: float) -> pd.DataFrame:
    out = df.drop_duplicates(subset="trip_id")
    return out[out["fare_amount"] >= min_fare].reset_index(drop=True)


class TripPipeline:
    def __init__(self, extractor: Extractor, loader: Loader, min_fare: float = 0.0):
        self.extractor = extractor
        self.loader = loader
        self.min_fare = min_fare

    def run(self) -> int:
        raw = validate(self.extractor.extract())
        clean = clean_trips(raw, self.min_fare)
        self.loader.load(clean)
        logger.info("rows in=%d out=%d", len(raw), len(clean))
        return len(clean)


def main(config: PipelineConfig) -> int:
    pipeline = TripPipeline(
        extractor=CsvExtractor(config.source_path),
        loader=CsvLoader(config.target_path),
        min_fare=config.min_fare,
    )
    return pipeline.run()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main(PipelineConfig(source_path="trips.csv", target_path="trips_clean.csv"))
```

Notice:
- `TripPipeline` never mentions CSV. Only `main()` knows the concrete classes.
- `validate` runs before any cleaning. Bad input stops the job with a clear message (**fail fast**).
- `logger`, not `print`: you get levels and timestamps, and Airflow captures it (Phase 2).
- `if __name__ == "__main__":` means tests can import the file without running the job.

## 5. Testing it: `test_pipeline.py`

```python
import pandas as pd
import pytest

from pipeline import (
    Extractor, Loader, PipelineConfig, TripPipeline, clean_trips, main, validate,
)


@pytest.fixture
def raw_trips():
    return pd.DataFrame({
        "trip_id": [1, 1, 2, 3],
        "vendor_id": [1, 1, 2, 1],
        "fare_amount": [25.5, 25.5, -4.0, 40.0],
    })


class FakeExtractor(Extractor):
    def __init__(self, df):
        self.df = df

    def extract(self):
        return self.df


class FakeLoader(Loader):
    def __init__(self):
        self.loaded = None

    def load(self, df):
        self.loaded = df


def test_clean_trips_drops_duplicates_and_low_fares(raw_trips):
    result = clean_trips(raw_trips, min_fare=0)
    assert result["trip_id"].tolist() == [1, 3]


def test_clean_trips_does_not_change_input(raw_trips):
    before = raw_trips.copy()
    clean_trips(raw_trips, min_fare=0)
    pd.testing.assert_frame_equal(raw_trips, before)


@pytest.mark.parametrize("min_fare, expected", [(0, 2), (30, 1), (100, 0)])
def test_min_fare_threshold(raw_trips, min_fare, expected):
    assert len(clean_trips(raw_trips, min_fare)) == expected


def test_validate_rejects_missing_column(raw_trips):
    with pytest.raises(ValueError, match="fare_amount"):
        validate(raw_trips.drop(columns="fare_amount"))


def test_pipeline_runs_without_real_files(raw_trips):
    loader = FakeLoader()
    count = TripPipeline(FakeExtractor(raw_trips), loader).run()
    assert count == 2
    assert loader.loaded["trip_id"].tolist() == [1, 3]


def test_main_end_to_end(raw_trips, tmp_path):
    src, dst = tmp_path / "in.csv", tmp_path / "out.csv"
    raw_trips.to_csv(src, index=False)
    assert main(PipelineConfig(str(src), str(dst))) == 2
    assert len(pd.read_csv(dst)) == 2
```

Run with `pytest -v` in the same folder.

| Piece | What it does |
|---|---|
| `@pytest.fixture` | Reusable test data. Each test gets a fresh copy, so tests can't affect each other |
| `@pytest.mark.parametrize` | One test, many inputs. Good for boundaries |
| `pytest.raises` | Checks that bad input fails, and with the right message |
| `tmp_path` | Built-in temporary folder for tests that need real files |
| `FakeExtractor` / `FakeLoader` | In-memory stand-ins. Possible only because of dependency injection |

**What to test, in order of value:** transform logic (many small tests), validation failures, then one end-to-end run on a tiny file. Don't test that `pd.read_csv` works; that's pandas' job.

**Code tests vs data tests:** pytest checks your *code* on made-up data before deploy. Data quality checks (dbt tests, Great Expectations, Day 31) check *real data* on every run. You need both, and interviewers do ask the difference.

## 6. Idempotency: the property interviewers look for

**Idempotent** = running the job twice for the same input leaves the same result as running it once. Schedulers retry failed jobs, so this matters in production.

- `CsvLoader` above overwrites its file, so a rerun is safe.
- A loader that **appends** would duplicate every row on a retry.
- Common warehouse fixes: overwrite the partition for that date, or `MERGE` on a unique key.

---

## Exercises

Copy `pipeline.py` and `test_pipeline.py` into a folder, and confirm the tests pass first.

1. Add a `JsonLinesExtractor` that reads newline-delimited JSON (`pd.read_json(path, lines=True)`). Run `TripPipeline` with it. How many lines of `TripPipeline` did you have to change, and which pattern made that possible?
2. Write a class that inherits from `Extractor` but doesn't define `extract()`. Create an object from it. What error do you get, and when: at class definition, at object creation, or when `extract()` is called?
3. Write a test where one row has a missing `fare_amount` (`None`). What does `clean_trips` do with that row, and does anything tell you it happened? Decide what a production pipeline should do, and change the code to match.
4. Write a pure function `add_fare_with_tax(df, rate)` that returns a new DataFrame with a `fare_with_tax` column (vectorized, from Day 4). Write two tests: values are correct, and the input DataFrame is unchanged.
5. Thought exercise, no code: a teammate's loader appends to a warehouse table. The job fails after loading but before reporting success, so Airflow retries it. What happens to the data? Give two ways to make it safe.

## Solutions

Full code: `pipeline.py` and `test_pipeline.py` in this folder (11 tests pass).

**1.** Zero lines of `TripPipeline` changed. **Dependency injection** makes that possible: the extractor is passed in, so only the wiring in `main()` picks the new class.
```python
class JsonLinesExtractor(Extractor):
    def __init__(self, path: str) -> None:
        self.path = path

    def extract(self) -> pd.DataFrame:
        return pd.read_json(self.path, lines=True)
```
Without `lines=True`, a JSON Lines file with more than one row fails with `ValueError: Trailing data`.

**2.** `TypeError`, at **object creation**. Defining the class is fine; Python refuses to create an object while an abstract method is missing.
```python
class CsvExtractor(Extractor):
    def __init__(self, path: str):
        self.path = path

CsvExtractor("trips.csv")   # TypeError: extract() is not implemented
```

**3.** The original code dropped the row silently, because `NaN >= min_fare` is always `False`. Filling with 0 is risky: it says "free ride" when the fare is unknown, and pulls the average down. Decision: drop the row and **log a warning with the count**.
```python
def clean_trips(df: pd.DataFrame, min_fare: float) -> pd.DataFrame:
    out = df.drop_duplicates(subset="trip_id")
    missing = out["fare_amount"].isna()
    if missing.any():
        logger.warning("dropped %d rows with missing fare_amount", missing.sum())
    out = out[out["fare_amount"].notna()]
    return out[out["fare_amount"] >= min_fare].reset_index(drop=True)
```

**4.** Work on a copy and return the copy, so the caller's DataFrame stays unchanged. `rate` is a fraction: 0.1 means 10%.
```python
def add_fare_with_tax(df: pd.DataFrame, rate: float) -> pd.DataFrame:
    out = df.copy()
    out["fare_with_tax"] = out["fare_amount"] * (1 + rate)
    return out
```
One-line version: `return df.assign(fare_with_tax=df["fare_amount"] * (1 + rate))`.

**5.** The retry loads the same rows again, so the table has **duplicates**. Two ways to make the load idempotent: `MERGE` on a unique key (existing rows are updated, not added again), or overwrite the partition for that date.

## Video
- YouTube, **Corey Schafer** channel: **"Python Tutorial: Unit Testing Your Code with the unittest Module"** (title verified, ~40 min). Uses `unittest`, not pytest, but the ideas are the same
- YouTube, **ArjanCodes** channel: search **"dependency injection data pipeline"**. They published a video that makes a load/transform/export pipeline testable with dependency injection (exact title not verified)

## Reference (docs only where no video covers it as well)
- pytest getting started: https://docs.pytest.org/en/stable/getting-started.html
- Python dataclasses: https://docs.python.org/3/library/dataclasses.html

---

Attempt the 5 exercises, come back when done — then **Day 06: Data Modeling (star vs snowflake, fact/dimension tables, OLAP vs OLTP)**.

## IMPORTANT (Interview): 3 ways to make a class read-only

| Case | Use | When |
|---|---|---|
| 1. Whole class, direct | `@dataclass(frozen=True)` | Default choice, e.g. pipeline config |
| 2. Whole class, by hand | Override `__setattr__` and `__delattr__` | Plain class, or to explain how `frozen` works inside |
| 3. Only one field | `@property` with no setter | Other fields must stay editable |

### Case 1: whole class, using `frozen=True`
```python
from dataclasses import dataclass, replace

@dataclass(frozen=True)
class Config:
    path: str
    min_fare: float = 0.0

c = Config("trips.csv")
# c.min_fare = 10            -> FrozenInstanceError
c2 = replace(c, min_fare=10)  # new object, c is unchanged
```

### Case 2: whole class, by hand
```python
class Config:
    def __init__(self, path, min_fare=0.0):
        # self.path = path would hit our own block below, so use the parent version
        object.__setattr__(self, "path", path)
        object.__setattr__(self, "min_fare", min_fare)

    def __setattr__(self, name, value):
        raise AttributeError(f"cannot assign to field '{name}'")

    def __delattr__(self, name):
        raise AttributeError(f"cannot delete field '{name}'")

c = Config("trips.csv")
# c.min_fare = 10            -> AttributeError
```
Python calls `__setattr__` on every `obj.x = value`, so blocking it there blocks all fields. `frozen=True` generates about the same code, and `@dataclass` also gives you `__init__`, `__repr__` and `__eq__`.

### Case 3: only one field
```python
class Config:
    def __init__(self, path, min_fare=0.0):
        self._path = path         # read-only through the property
        self.min_fare = min_fare  # normal, editable

    @property
    def path(self):
        return self._path

c = Config("trips.csv")
c.min_fare = 10              # works
# c.path = "x.csv"           -> AttributeError (no setter)
```

### Traps to mention
- **Freeze is shallow:** a list inside a frozen object can still be changed with `.append()`. Use a tuple.
- **Not a security lock:** `object.__setattr__(c, "path", "x")` gets past Cases 1 and 2, and `c._path = "x"` gets past Case 3. It stops accidents, not determined code.

**Interview line:** "I use a frozen dataclass for config. Inside, it blocks `__setattr__`. If only one field must be read-only, I use a property without a setter."

## IMPORTANT (Interview): dependency injection with multiple payment gateways

Inject a **dict of gateways**, pick one by name at runtime.

### `payments.py`
```python
from abc import ABC, abstractmethod


# 1. Contract
class PaymentGateway(ABC):
    @abstractmethod
    def charge(self, amount: float, currency: str) -> str: ...


# 2. Implementations (real API calls go here)
class StripeGateway(PaymentGateway):
    def charge(self, amount, currency):
        return f"stripe_txn_{amount}"


class RazorpayGateway(PaymentGateway):
    def charge(self, amount, currency):
        return f"rzp_txn_{amount}"


class PaypalGateway(PaymentGateway):
    def charge(self, amount, currency):
        return f"paypal_txn_{amount}"


# 3. Consumer: knows only the contract, never a concrete gateway
class OrderProcessor:
    def __init__(self, gateways: dict[str, PaymentGateway]):  # injected
        self.gateways = gateways

    def process(self, method: str, amount: float, currency: str = "INR") -> str:
        if method not in self.gateways:
            raise ValueError(f"unsupported payment method: {method}")
        return self.gateways[method].charge(amount, currency)


# 4. Wiring: the only place that names concrete classes
if __name__ == "__main__":
    processor = OrderProcessor({
        "stripe": StripeGateway(),
        "razorpay": RazorpayGateway(),
        "paypal": PaypalGateway(),
    })
    print(processor.process("stripe", 499.0))     # stripe_txn_499.0
    print(processor.process("razorpay", 250.0))   # rzp_txn_250.0
```

### `test_payments.py`
```python
from unittest.mock import MagicMock

import pytest

from payments import OrderProcessor, PaymentGateway


def test_uses_only_the_chosen_gateway():
    stripe = MagicMock(spec=PaymentGateway)
    razorpay = MagicMock(spec=PaymentGateway)
    razorpay.charge.return_value = "fake_txn_123"
    processor = OrderProcessor({"stripe": stripe, "razorpay": razorpay})

    assert processor.process("razorpay", 499.0) == "fake_txn_123"
    razorpay.charge.assert_called_once_with(499.0, "INR")
    stripe.charge.assert_not_called()


def test_rejects_unknown_method():
    with pytest.raises(ValueError, match="bitcoin"):
        OrderProcessor({}).process("bitcoin", 499.0)
```

### Likely follow-up questions
- **Add UPI?** New `UpiGateway` class + one line in the wiring. `OrderProcessor` doesn't change (Open/Closed Principle).
- **Which patterns?** Dependency injection = gateways are passed in. Strategy = one is chosen at runtime.
- **Without DI?** `if method == "stripe": StripeGateway()...` inside `process`. Every new gateway edits that class, and tests risk calling the real API.
- **Why `spec=PaymentGateway`?** The mock rejects methods the contract doesn't have, so a typo like `.chrage()` fails.
- **Real money?** Use `Decimal`, not `float`, and send an idempotency key so a retry doesn't charge twice (same idea as section 6).

**Same idea in a pipeline:** `PaymentGateway` = `Extractor`, `StripeGateway` = `CsvExtractor`, `OrderProcessor` = `TripPipeline`.

**Interview line:** "`OrderProcessor` depends on the `PaymentGateway` contract, not on Stripe. Gateways are passed in, so I can add or mock one without touching order logic."
