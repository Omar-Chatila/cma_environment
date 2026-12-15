"""Small public workflows for environmental trajectory annotation."""

from enum import Enum
from pathlib import Path

import movingpandas as mpd

from .crs import ProjectionType, _coerce_projection
from .terrain_annotator import annotate_trajectory_collection_environment


class RangeType(str, Enum):
    """Spatial range used to select the environmental data source."""

    LOCAL = "local"
    LONG_RANGE = "long_range"


def _coerce_range_type(value) -> RangeType:
    if isinstance(value, RangeType):
        return value
    try:
        return RangeType(str(value).lower())
    except ValueError as error:
        choices = ", ".join(item.value for item in RangeType)
        raise ValueError(f"range_type must be one of: {choices}") from error


def annotate_study_pickle(
    trajectories: mpd.TrajectoryCollection,
    output_directory: str | Path,
    *,
    range_type: RangeType | str = RangeType.LOCAL,
    resolution: int = 1000,
    add_utm: bool = True,
    projection: ProjectionType | str = ProjectionType.UTM,
) -> mpd.TrajectoryCollection:
    """
    Environmentally annotate an in-memory MovingPandas collection.

    ``RangeType.LOCAL`` fetches ESA WorldCover. ``RangeType.LONG_RANGE``
    rasterizes packaged land polygons and records only land or water. Each
    animal receives coordinates in the UTM zone containing that animal's
    spatial centre, or in WGS84/UPS when its track reaches a polar cap.
    ``projection="ltmp"`` instead uses ellipsoidal WGS84 Transverse Mercator
    centred on the spherical mean, with unit central scale and zero offsets.
    This choice is independent of ``range_type``. LTMP adds ``ltmp_x``,
    ``ltmp_y``, ``ltmp_lon_0``, and ``ltmp_lat_0`` without changing geometry
    or the collection CRS. ``add_utm`` independently adds legacy UTM columns.

    ``resolution`` is the maximum grid dimension in cells for each animal.
    The annotated trajectory collection is returned and is not pickled.
    """

    selected_range = _coerce_range_type(range_type)
    selected_projection = _coerce_projection(projection)
    artifact_directory = (
        Path(output_directory)
    )
    return annotate_trajectory_collection_environment(
        trajectories,
        is_long_range=selected_range is RangeType.LONG_RANGE,
        resolution=resolution,
        output_directory=artifact_directory,
        add_utm=add_utm,
        projection=selected_projection,
    )
