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
    
class JsonLinesExtractor(Extractor):
    def __init__(self, path: str) -> None:
        self.path = path

    def extract(self) -> pd.DataFrame:
        return pd.read_json(self.path, lines=True)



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
    missing = out["fare_amount"].isna()
    if missing.any():
        logger.warning("dropped %d rows with missing fare_amount", missing.sum())
    out = out[out["fare_amount"].notna()]
    return out[out["fare_amount"] >= min_fare].reset_index(drop=True)

def add_fare_with_tax(df: pd.DataFrame, rate: float) -> pd.DataFrame:
    fare_with_taxdf = df.copy()
    fare_with_taxdf["fare_with_tax"] = fare_with_taxdf["fare_amount"] * (1 + rate)
    return fare_with_taxdf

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
        extractor=JsonLinesExtractor(config.source_path),
        loader=CsvLoader(config.target_path),
        min_fare=config.min_fare,
    )
    return pipeline.run()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main(PipelineConfig(source_path="trips.json", target_path="trips_clean.csv"))