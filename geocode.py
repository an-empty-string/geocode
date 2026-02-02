import os
import sqlite3
import sys
from typing import Optional, Protocol, Tuple

STREET_SUFFIXES = [
    "DR",
    "LN",
    "CT",
    "RD",
    "TRL",
    "PL",
    "WAY",
    "CIR",
    "AVE",
    "ST",
    "TER",
]

STREET_DIRECTIONS = ["N", "S", "E", "W", "NW", "NE", "SW", "SE"]


def concat_parts(*parts):
    return " ".join(str(c) for c in parts if c)


def connect_spatialite(path):
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), path)
    db = sqlite3.connect(path)
    db.enable_load_extension(True)
    spatialite = os.getenv("SPATIALITE_PATH", "mod_spatialite")
    db.execute(f'SELECT load_extension("{spatialite}")')
    return db


def get_latlon(x):
    lon, lat = x.removeprefix("POINT(").removesuffix(")").split()
    return float(lat), float(lon)


class Geocoder(Protocol):
    def geocode_by_parts(
        self,
        number: str,
        street: str,
        street_suffix: Optional[str],
        street_direction: Optional[str],
        city: Optional[str],
    ) -> Optional[Tuple[float, float]]: ...

    def split_address(self, address):
        address = address.split()

        number = address[0]

        suffix = None
        direction = None
        if address[-1] in STREET_SUFFIXES:
            street = " ".join(address[1:-1])
            suffix = address[-1]

        elif address[-1] in STREET_DIRECTIONS:
            direction = address[-1]

            if address[-2] in STREET_SUFFIXES:
                street = " ".join(address[1:-2])
                suffix = address[-2]
            else:
                street = " ".join(address[1:-1])

        else:
            street = " ".join(address[1:])

        return number, street, suffix, direction

    def geocode(self, address, city=None):
        return self.geocode_by_parts(*self.split_address(address), city=city)


class SpatialiteGeocoder(Geocoder):
    def __init__(self, sqlite_path, layer_name):
        self.db = connect_spatialite(sqlite_path)
        self.layer = layer_name

    @staticmethod
    def _query_single_geometry(db, layer, conditions, args):
        cur = db.cursor()
        cur.execute(
            f"""
            SELECT astext(transform(geometry, 4326)) FROM {layer} WHERE {conditions}
            """,
            args,
        )
        result = cur.fetchall()
        cur.close()

        if len(result) == 1:
            return get_latlon(result[0][0])

        if len(result) > 1:
            print(
                f"WARNING: query for {conditions} with {args} returned multiple results, continuing anyway!",
                file=sys.stderr,
            )
            return get_latlon(result[0][0])

        return None


class LimestoneCountyCentroidGeocoder(SpatialiteGeocoder):
    def _try_search_prefix(self, parts, city):
        return self._query_single_geometry(
            self.db,
            self.layer,
            "propertyaddr1 LIKE ? AND mailcity LIKE ?",
            (f"{parts}%", f"{city}%"),
        )

    def geocode_by_parts(
        self, number, street, street_suffix=None, street_direction=None, city=None
    ):
        candidates = [
            concat_parts(number, street, street_suffix, street_direction),
            concat_parts(number, street, street_suffix, None),
            concat_parts(number, street, None, None),
        ]

        for candidate in candidates:
            if result := self._try_search_prefix(candidate, city):
                return result


class HuntsvilleAddressPointGeocoder(SpatialiteGeocoder):
    street_name_column = "street_name"

    def geocode_by_parts(
        self, number, street, street_suffix=None, street_direction=None, city=None
    ):
        predicates = [
            ("address = ?", number),
            (
                f"{self.street_name_column} LIKE ?",
                concat_parts(street, street_suffix, street_direction) + "%",
            ),
            ("upper(mail_city) = ?", city.upper() if city else None),
        ]

        conditions = []
        args = []

        for field, value in predicates:
            if value:
                conditions.append(field)
                args.append(value)

        return self._query_single_geometry(
            self.db, self.layer, " AND ".join(conditions), tuple(args)
        )


class MadisonAddressPointGeocoder(HuntsvilleAddressPointGeocoder):
    street_name_column = "street_nam"


class CompositeGeocoder(Geocoder):
    def __init__(self, *geocoders):
        self.geocoders = geocoders

    def geocode_by_parts(self, *args, **kwargs):
        for geocoder in self.geocoders:
            if result := geocoder.geocode_by_parts(*args, **kwargs):
                return result

        return None


def get_geocoder():
    return CompositeGeocoder(
        MadisonAddressPointGeocoder(
            "data/mad_hd25_address_points_real.sqlite", "mad_hd25_address_points"
        ),
        HuntsvilleAddressPointGeocoder(
            "data/hsv_hd25_address_points.sqlite", "hsv_hd25_address_points"
        ),
        LimestoneCountyCentroidGeocoder(
            "data/limestone_parcel_centroids.sqlite", "limestone_parcel_centroids"
        ),
    )
