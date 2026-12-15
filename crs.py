from enum import Enum
from typing import Tuple

import numpy as np
from pyproj import CRS

from . import padded_bbox
import movingpandas as mpd


WGS84 = CRS.from_epsg(4326)
UTM_MIN_LAT = -80.0
UTM_MAX_LAT = 84.0
UPS_NORTH = CRS.from_epsg(32661)
UPS_SOUTH = CRS.from_epsg(32761)
_ROUNDTRIP_TOLERANCE_M = 0.01


class ProjectionType(str, Enum):
    """Metric grid projection, independent of environmental range type."""

    UTM = "utm"
    LTMP = "ltmp"


def _coerce_projection(value):
    try:
        return value if isinstance(value, ProjectionType) else ProjectionType(str(value).lower())
    except ValueError as error:
        raise ValueError("projection must be one of: utm, ltmp") from error


def spherical_center_lonlat(df):
    """Mean of WGS84 point unit vectors, returned as longitude/latitude degrees.

    Reject a near-zero mean vector: antipodal/balanced global samples have no
    well-defined spherical mean. Point multiplicity weights the centre.
    """
    geodataframe_center_lonlat(df)  # Validate CRS, geometry, and coordinates.
    geometry = df.to_crs(WGS84).geometry
    lon, lat = np.deg2rad(geometry.x.to_numpy()), np.deg2rad(geometry.y.to_numpy())
    x = np.mean(np.cos(lat) * np.cos(lon))
    y = np.mean(np.cos(lat) * np.sin(lon))
    z = np.mean(np.sin(lat))
    if np.linalg.norm([x, y, z]) < 1e-12:
        raise ValueError("trajectory has no well-defined spherical centre")
    # Longitude is arbitrary when the mean lies exactly on a pole.
    lon_0 = 0.0 if np.hypot(x, y) < 1e-12 else float(np.rad2deg(np.arctan2(y, x)))
    lat_0 = float(np.rad2deg(np.arctan2(z, np.hypot(x, y))))
    return lon_0, lat_0


def ltmp_crs_for_lonlat(lon_0, lat_0):
    """Reconstruct ellipsoidal WGS84 LTMP from its centre in degrees.

    Central scale is one; false easting/northing are zero, and units are metres.
    """
    if not np.isfinite(lon_0) or not -180.0 <= lon_0 <= 180.0:
        raise ValueError("longitude must be finite and in [-180, 180]")
    if not np.isfinite(lat_0) or not -90.0 <= lat_0 <= 90.0:
        raise ValueError("latitude must be finite and in [-90, 90]")
    return CRS.from_proj4(
        f"+proj=tmerc +lon_0={lon_0} +lat_0={lat_0} +k_0=1 "
        "+x_0=0 +y_0=0 +datum=WGS84 +units=m +no_defs +type=crs"
    )


def ltmp_crs_for_geodataframe(df):
    """Centre LTMP on the spherical mean and check all point round trips.

    LTMP is a local projection. An unusable track raises rather than silently
    substituting UTM/UPS and changing the requested projection.
    """
    target = ltmp_crs_for_lonlat(*spherical_center_lonlat(df))
    geometry = df.to_crs(WGS84).geometry
    try:
        error = _roundtrip_error_m(geometry.x.to_numpy(), geometry.y.to_numpy(), target)
    except (RuntimeError, ValueError, OverflowError) as cause:
        raise RuntimeError("LTMP projection failed its round-trip quality check") from cause
    if error > _ROUNDTRIP_TOLERANCE_M:
        raise RuntimeError("LTMP projection failed its round-trip quality check")
    return target


def _add_ltmp_columns(df):
    lon_0, lat_0 = spherical_center_lonlat(df)
    target = ltmp_crs_for_geodataframe(df)
    projected = df.to_crs(target)
    result = df.copy()
    result["ltmp_x"] = projected.geometry.x.to_numpy()
    result["ltmp_y"] = projected.geometry.y.to_numpy()
    result["ltmp_lon_0"] = lon_0
    result["ltmp_lat_0"] = lat_0
    return result


def _transformer_cls():
    from pyproj import Transformer

    return Transformer


def reproject_to_utm(infile, outfile=None):
    import rioxarray

    da = rioxarray.open_rasterio(infile)

    if da.rio.crs is None:
        raise ValueError("Raster must have a CRS")
    bounds = da.rio.transform_bounds(WGS84)
    center_lon = (bounds[0] + bounds[2]) / 2
    center_lat = (bounds[1] + bounds[3]) / 2

    if bounds[1] < UTM_MIN_LAT and bounds[3] > UTM_MAX_LAT:
        raise ValueError("one projected CRS cannot represent both polar caps")
    if bounds[3] > UTM_MAX_LAT:
        target_crs = UPS_NORTH
    elif bounds[1] < UTM_MIN_LAT:
        target_crs = UPS_SOUTH
    else:
        target_crs = projected_crs_for_lonlat(center_lon, center_lat)
    epsg_code = target_crs.to_epsg()

    print(f"Reprojecting to EPSG:{epsg_code} for center coordinates: {center_lon}, {center_lat}")

    da_utm = da.rio.reproject(target_crs)

    if outfile:
        da_utm.rio.to_raster(outfile, compress="LZW")

    return (outfile if outfile else da_utm), epsg_code


def lonlat_bbox_to_utm(min_lon, min_lat, max_lon, max_lat, epsg_code):
    Transformer = _transformer_cls()
    transformer = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg_code}", always_xy=True)
    xs, ys = transformer.transform(
        [min_lon, min_lon, max_lon, max_lon],
        [min_lat, max_lat, min_lat, max_lat],
        errcheck=True,
    )
    return min(xs), min(ys), max(xs), max(ys)


def utm_bbox_to_lonlat(min_x, min_y, max_x, max_y, epsg_code):
    Transformer = _transformer_cls()
    transformer = Transformer.from_crs(f"EPSG:{epsg_code}", "EPSG:4326", always_xy=True)
    lons, lats = transformer.transform(
        [min_x, min_x, max_x, max_x],
        [min_y, max_y, min_y, max_y],
        errcheck=True,
    )
    return min(lons), min(lats), max(lons), max(lats)


def utm_to_lonlat(x, y, epsg_code):
    Transformer = _transformer_cls()
    transformer = Transformer.from_crs(f"EPSG:{epsg_code}", "EPSG:4326", always_xy=True)
    lon, lat = transformer.transform(x, y)
    return lon, lat


def geodetic_to_utm(lon, lat, epsg_code):
    Transformer = _transformer_cls()
    transformer = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg_code}", always_xy=True)
    x, y = transformer.transform(lon, lat)
    return x, y


def utm_zone_from_lon(lon, lat=None):
    if not np.isfinite(lon) or not -180.0 <= lon <= 180.0:
        raise ValueError("longitude must be finite and in [-180, 180]")
    if lat is not None:
        if not np.isfinite(lat) or not UTM_MIN_LAT <= lat <= UTM_MAX_LAT:
            raise ValueError("UTM latitude must be finite and in [-80, 84]")
        if 56.0 <= lat < 64.0 and 3.0 <= lon < 12.0:
            return 32
        if 72.0 <= lat <= 84.0:
            if 0.0 <= lon < 9.0:
                return 31
            if 9.0 <= lon < 21.0:
                return 33
            if 21.0 <= lon < 33.0:
                return 35
            if 33.0 <= lon < 42.0:
                return 37
    return min(60, max(1, int((lon + 180) // 6) + 1))


def utm_crs_for_lonlat(lon, lat):
    """Return a WGS84 UTM CRS, or UPS outside UTM's latitude domain.

    The historic function name is retained for API compatibility. New code may
    use :func:`projected_crs_for_lonlat`, which describes the behaviour more
    accurately.
    """
    return projected_crs_for_lonlat(lon, lat)


def projected_crs_for_lonlat(lon, lat):
    """Select WGS84/UTM for mid-latitudes and WGS84/UPS for polar caps."""
    if not np.isfinite(lon) or not -180.0 <= lon <= 180.0:
        raise ValueError("longitude must be finite and in [-180, 180]")
    if not np.isfinite(lat) or not -90.0 <= lat <= 90.0:
        raise ValueError("latitude must be finite and in [-90, 90]")
    if lat > UTM_MAX_LAT:
        return UPS_NORTH
    if lat < UTM_MIN_LAT:
        return UPS_SOUTH
    zone = utm_zone_from_lon(lon, lat)
    return CRS.from_epsg((32600 if lat >= 0 else 32700) + zone)


def geodataframe_center_lonlat(df):
    """Return a dateline-safe representative centre for a GeoDataFrame."""
    if df.crs is None:
        raise ValueError("Trajectory data frame must have a CRS")
    if df.empty:
        raise ValueError("Trajectory data frame contains no points")

    lonlat = df.to_crs(WGS84)
    if not lonlat.geometry.geom_type.eq("Point").all():
        raise ValueError("Trajectory geometries must all be Points")
    longitudes_raw = lonlat.geometry.x.to_numpy()
    latitudes = lonlat.geometry.y.to_numpy()
    if not np.isfinite(longitudes_raw).all() or not np.isfinite(latitudes).all():
        raise ValueError("Trajectory coordinates must be finite")
    if ((longitudes_raw < -180.0) | (longitudes_raw > 180.0)).any():
        raise ValueError("Trajectory longitudes must be in [-180, 180]")
    if ((latitudes < -90.0) | (latitudes > 90.0)).any():
        raise ValueError("Trajectory latitudes must be in [-90, 90]")

    longitudes = np.sort(np.mod(longitudes_raw, 360.0))
    wrapped = np.append(longitudes, longitudes[0] + 360.0)
    largest_gap_index = int(np.argmax(np.diff(wrapped)))
    arc_start = wrapped[largest_gap_index + 1]
    arc_length = 360.0 - (wrapped[largest_gap_index + 1] - wrapped[largest_gap_index])
    center_lon = float((arc_start + 0.5 * arc_length) % 360.0)
    if center_lon > 180.0:
        center_lon -= 360.0
    min_lat, max_lat = latitudes.min(), latitudes.max()
    center_lat = float(0.5 * (min_lat + max_lat))
    return center_lon, center_lat


def utm_crs_for_geodataframe(df):
    """Compatibility alias for :func:`projected_crs_for_geodataframe`."""
    return projected_crs_for_geodataframe(df)


def _roundtrip_error_m(lons, lats, target_crs):
    """Return maximum geodesic error after forward/inverse projection."""
    Transformer = _transformer_cls()
    fwd = Transformer.from_crs(WGS84, target_crs, always_xy=True)
    inv = Transformer.from_crs(target_crs, WGS84, always_xy=True)
    xs, ys = fwd.transform(lons, lats, errcheck=True)
    restored_lons, restored_lats = inv.transform(xs, ys, errcheck=True)
    from pyproj import Geod

    _, _, errors = Geod(ellps="WGS84").inv(lons, lats, restored_lons, restored_lats)
    error = float(np.max(np.abs(errors)))
    if not np.isfinite(error):
        raise RuntimeError("projection produced non-finite coordinates")
    return error


def projected_crs_for_geodataframe(df):
    """Choose a usable metric CRS for all points in one trajectory.

    A track containing a point outside UTM's domain uses UPS. For a track in
    UTM's domain, the centre zone is accepted only after a centimetre-level
    forward/inverse quality check. If that check fails in the UPS area
    (60--90 degrees north or south), UPS is used as a safe fallback.
    """
    center_lon, center_lat = geodataframe_center_lonlat(df)
    lonlat = df.to_crs(WGS84)
    lons = lonlat.geometry.x.to_numpy()
    lats = lonlat.geometry.y.to_numpy()

    has_north_polar_point = bool((lats > UTM_MAX_LAT).any())
    has_south_polar_point = bool((lats < UTM_MIN_LAT).any())
    if has_north_polar_point and has_south_polar_point:
        raise ValueError("one projected CRS cannot represent points at both polar caps")

    if has_north_polar_point:
        candidate = UPS_NORTH
    elif has_south_polar_point:
        candidate = UPS_SOUTH
    else:
        candidate = projected_crs_for_lonlat(center_lon, center_lat)

    try:
        if _roundtrip_error_m(lons, lats, candidate) <= _ROUNDTRIP_TOLERANCE_M:
            return candidate
    except (RuntimeError, ValueError, OverflowError):
        pass

    fallback = None
    if float(np.min(lats)) >= 60.0:
        fallback = UPS_NORTH
    elif float(np.max(lats)) <= -60.0:
        fallback = UPS_SOUTH
    if fallback is None:
        raise RuntimeError("selected UTM projection failed its round-trip quality check")
    if _roundtrip_error_m(lons, lats, fallback) > _ROUNDTRIP_TOLERANCE_M:
        raise RuntimeError("UPS projection failed its round-trip quality check")
    return fallback


def make_segment_transformer(min_lon, min_lat, max_lon, max_lat):
    Transformer = _transformer_cls()
    values = [min_lon, min_lat, max_lon, max_lat]
    if not np.isfinite(values).all():
        raise ValueError("longitude/latitude bounding box must be finite")
    if not -180.0 <= min_lon <= max_lon <= 180.0:
        raise ValueError("longitude bounding box must be ordered within [-180, 180]")
    if not -90.0 <= min_lat <= max_lat <= 90.0:
        raise ValueError("latitude bounding box must be ordered within [-90, 90]")
    center_lon = 0.5 * (min_lon + max_lon)
    center_lat = 0.5 * (min_lat + max_lat)

    if min_lat < UTM_MIN_LAT and max_lat > UTM_MAX_LAT:
        raise ValueError("one projected CRS cannot represent both polar caps")
    if max_lat > UTM_MAX_LAT:
        target_crs = UPS_NORTH
    elif min_lat < UTM_MIN_LAT:
        target_crs = UPS_SOUTH
    else:
        target_crs = projected_crs_for_lonlat(center_lon, center_lat)
    zone = utm_zone_from_lon(center_lon, center_lat) if target_crs != UPS_NORTH and target_crs != UPS_SOUTH else 0
    hemi = "N" if center_lat >= 0 else "S"
    epsg = target_crs.to_epsg()

    fwd = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    inv = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True)

    return fwd, inv, zone, hemi, epsg


def padded_utm_bbox(min_lon, min_lat, max_lon, max_lat, padding, max_cell_size):
    fwd, inv, zone, hemi, epsg = make_segment_transformer(min_lon, min_lat, max_lon, max_lat)
    corners_lonlat = [
        (min_lon, min_lat),
        (min_lon, max_lat),
        (max_lon, min_lat),
        (max_lon, max_lat),
    ]
    corners_utm = [fwd.transform(lon, lat) for lon, lat in corners_lonlat]

    xs = [p[0] for p in corners_utm]
    ys = [p[1] for p in corners_utm]

    min_utm_x = min(xs)
    max_utm_x = max(xs)
    min_utm_y = min(ys)
    max_utm_y = max(ys)
    pad_x = max((max_utm_x - min_utm_x) * padding, max_cell_size)
    pad_y = max((max_utm_y - min_utm_y) * padding, max_cell_size)

    utm_bbox = (
        min_utm_x - pad_x,
        min_utm_y - pad_y,
        max_utm_x + pad_x,
        max_utm_y + pad_y,
    )
    return utm_bbox, zone, hemi, epsg, fwd, inv


def grid_to_geo_walk(walk_segment, utm_bbox, width, height, inv_transformer):
    min_x, min_y, max_x, max_y = utm_bbox
    result = []

    for x, y in walk_segment:
        if width < 1 or height < 1:
            raise ValueError("grid dimensions must be positive")
        if not 0 <= x < width or not 0 <= y < height:
            raise ValueError("grid coordinates are outside the grid")
        utm_x = 0.5 * (min_x + max_x) if width == 1 else min_x + x / (width - 1) * (max_x - min_x)
        utm_y = 0.5 * (min_y + max_y) if height == 1 else max_y - y / (height - 1) * (max_y - min_y)
        lon, lat = inv_transformer.transform(utm_x, utm_y)
        result.append((lon, lat))

    return result

def bbox_utm(traj, padding=0.1):
    utm_traj = traj_utm(traj)
    min_x, min_y, max_x, max_y = utm_traj.df.total_bounds
    return padded_bbox(min_x, min_y, max_x, max_y, padding=padding), utm_traj.crs.to_epsg()

def traj_utm(traj):
    utm_crs = utm_crs_for_geodataframe(traj.df)
    return mpd.Trajectory(traj.df.to_crs(utm_crs), traj.id)


def utm_to_grid(nx: int, ny:int, utm_bbox:Tuple[int, int, int, int], utm_x:int, utm_y:int):
    if nx < 1 or ny < 1:
        raise ValueError("grid dimensions must be positive")
    xmin, ymin, xmax, ymax = utm_bbox
    if not np.isfinite([xmin, ymin, xmax, ymax]).all() or xmax <= xmin or ymax <= ymin:
        raise ValueError("projected bounding box must be finite and have positive area")
    utm_x = np.asarray(utm_x)
    utm_y = np.asarray(utm_y)
    if not np.isfinite(utm_x).all() or not np.isfinite(utm_y).all():
        raise ValueError("projected coordinates must be finite")
    if ((utm_x < xmin) | (utm_x > xmax) | (utm_y < ymin) | (utm_y > ymax)).any():
        raise ValueError("projected coordinates must lie inside the grid bounding box")
    x = np.zeros_like(utm_x, dtype=int) if nx == 1 else np.round((utm_x - xmin) / (xmax - xmin) * (nx - 1)).astype(int)
    y = np.zeros_like(utm_y, dtype=int) if ny == 1 else np.round((ymax - utm_y) / (ymax - ymin) * (ny - 1)).astype(int)
    return x, y


def grid_shape_from_bbox(bbox_utm, resolution):
    """Compute regular grid shape (width, height) from a UTM bounding box."""
    if not isinstance(resolution, (int, np.integer)) or isinstance(resolution, bool) or resolution < 1:
        raise ValueError("resolution must be a positive integer")
    xmin, ymin, xmax, ymax = bbox_utm
    if not np.isfinite([xmin, ymin, xmax, ymax]).all() or xmax <= xmin or ymax <= ymin:
        raise ValueError("projected bounding box must be finite and have positive area")
    width_m = xmax - xmin
    height_m = ymax - ymin

    if width_m >= height_m:
        nx = resolution
        ny = max(1, int(resolution * height_m / width_m))
    else:
        ny = resolution
        nx = max(1, int(resolution * width_m / height_m))

    return nx, ny


def grid_to_geo(x, y, utm_bbox, width, height, epsg):
    min_x, min_y, max_x, max_y = utm_bbox

    if width < 1 or height < 1:
        raise ValueError("grid dimensions must be positive")
    if not 0 <= x < width or not 0 <= y < height:
        raise ValueError("grid coordinates are outside the grid")
    utm_x = 0.5 * (min_x + max_x) if width == 1 else min_x + x / (width - 1) * (max_x - min_x)
    utm_y = 0.5 * (min_y + max_y) if height == 1 else max_y - y / (height - 1) * (max_y - min_y)

    lon, lat = utm_to_lonlat(utm_x, utm_y, epsg)
    return lon, lat
