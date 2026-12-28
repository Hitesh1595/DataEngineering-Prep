import pandas as pd
import pytest

from pipeline import (
    Extractor, Loader, PipelineConfig, TripPipeline, add_fare_with_tax, clean_trips,
    main, validate,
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
    src, dst = tmp_path / "in.jsonl", tmp_path / "out.csv"
    raw_trips.to_json(src, orient="records", lines=True)
    assert main(PipelineConfig(str(src), str(dst))) == 2
    assert len(pd.read_csv(dst)) == 2


# Exercise 3: missing fare is dropped, with a warning
def test_clean_trips_drops_missing_fare_and_warns(caplog):
    df = pd.DataFrame({
        "trip_id": [1, 2],
        "vendor_id": [1, 2],
        "fare_amount": [25.5, None],
    })
    result = clean_trips(df, min_fare=0)
    assert result["trip_id"].tolist() == [1]
    assert "dropped 1 rows" in caplog.text


# Exercise 4: rate is a fraction, so 0.1 means 10% tax
def test_add_fare_with_tax_values():
    df = pd.DataFrame({"fare_amount": [100.0, 50.0]})
    result = add_fare_with_tax(df, rate=0.1)
    assert result["fare_with_tax"].tolist() == pytest.approx([110.0, 55.0])


def test_add_fare_with_tax_does_not_change_input():
    df = pd.DataFrame({"fare_amount": [100.0, 50.0]})
    before = df.copy()
    add_fare_with_tax(df, rate=0.1)
    pd.testing.assert_frame_equal(df, before)
