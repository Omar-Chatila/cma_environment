# environmentcma

Environmental annotation helpers for MovingPandas trajectory collections.

## Annotate a movingpandas.TrajectoryCollection

```python
import movingpandas as mpd
from environmentcma import RangeType, ProjectionType, annotate_study_pickle

trajectories: mpd.TrajectoryCollection
artifacts_dir: str | Path

annotated = annotate_study_pickle(
    trajectories=trajectories,
    output_directory=artifacts_dir,
    range_type=RangeType.LONG_RANGE,
    resolution=1000,
    add_utm=True,
)
```

`RangeType.LOCAL` fetches ESA WorldCover classes. `RangeType.LONG_RANGE`
uses the packaged Natural Earth land polygons and annotates only `Land` or
`Water`. Processing and CRS selection happen independently for each animal.
Mid-latitude fixes are transformed to the UTM zone containing the spatial
centre of that animal's track. Tracks reaching north of 84°N or south of 80°S
use WGS 84 / UPS North (EPSG:32661) or South (EPSG:32761), respectively.

Choose the metric grid projection independently of `range_type`:

```python
annotated = annotate_study_pickle(
    trajectories,
    artifacts_dir,
    range_type=RangeType.LONG_RANGE,  # LOCAL works with either projection too
    projection=ProjectionType.LTMP,  # or "ltmp"; default is ProjectionType.UTM
    resolution=1000,
    add_utm=False,
)
```

LTMP uses PROJ's ellipsoidal WGS 84 Transverse Mercator (`+proj=tmerc`),
centred on the mean of the trajectory's 3D unit vectors. Its parameters are
`lon_0`/`lat_0` at that spherical mean, `k_0=1`, `x_0=y_0=0`, and metre units.
The centre maps to `(0, 0)` and scale is one along the central meridian.
LTMP is conformal: local directional scales are equal, although their shared
scale increases away from the central meridian. Centering does not guarantee
less distortion than UTM for every trajectory, or a globally optimal centre.
See [PROJ's Transverse Mercator documentation](https://proj.org/en/stable/operations/projections/tmerc.html).

Selecting LTMP always adds `ltmp_x`, `ltmp_y` (metres) and `ltmp_lon_0`,
`ltmp_lat_0` (degrees, constant per trajectory). Original geometry and the
trajectory/collection CRS remain unchanged. `add_utm=True` independently adds
legacy UTM/UPS columns, including when LTMP is selected. Reconstruct the LTMP
CRS with `ltmp_crs_for_lonlat(lon_0, lat_0)` to invert the stored coordinates.
LTMP and UTM/UPS grids use their respective projected bounding boxes and sample
rasters at the same nodes represented by `grid_x`/`grid_y`. LTMP grid artifact
names include `_ltmp`; default UTM artifact names retain their existing form.

LTMP checks all trajectory point round trips against the same 1 cm tolerance
as UTM/UPS. An undefined spherical mean (e.g. balanced antipodal points) or an
unusable projection raises an error; LTMP does not silently fall back to another
projection. The environmental raster restriction on antimeridian crossings
still applies. Benchmark CSVs and plots compare LTMP with UTM/UPS at all grid
resolutions, and include LTMP in distance, local scale, and anisotropy comparisons.

The returned value is the annotated `movingpandas.TrajectoryCollection`.
Generated rasters and discrete grids are stored in `output_directory`.

## Inputs and data contract

`annotate_study_pickle` retains its historical name but accepts an in-memory
`movingpandas.TrajectoryCollection`; it does not open a pickle. The contract is:

- Every trajectory has a non-empty GeoDataFrame with a declared CRS and only
  `Point` geometries. Coordinates must become finite longitude/latitude values
  in the closed ranges `[-180, 180]` and `[-90, 90]` after conversion to
  EPSG:4326.
- MovingPandas requires a datetime index and a trajectory identifier. IDs
  should be unique because they are also used in artifact names.
- A single animal may not contain points in both polar caps. Environmental
  raster creation currently rejects antimeridian-crossing tracks rather than
  silently constructing an almost-global bounding box.
- `output_directory` must be writable. `resolution` is a positive integer and
  is the maximum of the grid width and height; the other dimension preserves
  the projected bounding-box aspect ratio. `RangeType.LOCAL` requires network
  access to Microsoft Planetary Computer, while `LONG_RANGE` is local.
- `add_utm=True` adds `utm_x`, `utm_y`, and `utm_crs`. These names are kept for
  backward compatibility. At a polar cap the values are UPS coordinates, so
  downstream code must inspect `utm_crs` instead of assuming UTM.
- `grid_x` increases west-to-east and `grid_y` increases north-to-south. Both
  are zero-based integer node indices. `terrain` and `terrain_name` contain the
  sampled class and its readable name.

Malformed input intentionally raises `ValueError` with a contract-specific
message. The tests cover missing CRS, empty frames, non-point geometry,
non-finite/out-of-range coordinates, degenerate bounding boxes, and grid
coordinates outside their bounding box. Pickle fixtures in the quality tests
are repository-owned and trusted; never load an untrusted pickle.

## Projection selection and fallback

For a track fully inside the UTM domain, `-80° <= latitude <= 84°`, the code
selects a WGS 84 UTM zone from the dateline-safe centre longitude. If any point
is beyond that domain, it selects the appropriate UPS CRS. Every candidate is
checked by projecting all points forward and backward and measuring WGS 84
geodesic separation. The accepted maximum is 1 cm. A PROJ runtime error,
non-finite result, or larger error causes a track in the UPS area (at least
60°N or at most 60°S) to retry with UPS. Failure of that retry is surfaced as a
`RuntimeError`.

### WGS 84 ellipsoid

All transformations use

$$
a=6\,378\,137\ \mathrm{m},\qquad
f=1/298.257223563,\qquad
e^2=f(2-f),\qquad e'^2=\frac{e^2}{1-e^2}.
$$

Input longitude `lambda` and latitude `phi` are angular geodetic coordinates;
projected `E` and `N` are metres. `pyproj`/PROJ evaluates the authoritative
EPSG transformations, including their inverse.

### UTM (Transverse Mercator)

The zone is

$$
z=\min(60,\max(1,\lfloor(\lambda_{deg}+180)/6\rfloor+1)),\qquad
\lambda_0=(6z-183)^\circ.
$$

The standard Norway and Svalbard overrides are applied: zone 32 for
56°N–64°N and 3°E–12°E, and zones 31/33/35/37 for the widened Svalbard bands
between 72°N and 84°N.

With scale `k0 = 0.9996`, false easting `FE = 500000 m`, false northing
`FN = 0 m` in the north and `10000000 m` in the south, define

$$
\nu=\frac{a}{\sqrt{1-e^2\sin^2\phi}},\quad
T=\tan^2\phi,\quad C=e'^2\cos^2\phi,\quad
A=(\lambda-\lambda_0)\cos\phi.
$$

The meridional arc is

$$
M=a\left[\left(1-\frac{e^2}{4}-\frac{3e^4}{64}-\frac{5e^6}{256}\right)\phi
-\left(\frac{3e^2}{8}+\frac{3e^4}{32}+\frac{45e^6}{1024}\right)\sin 2\phi
+\left(\frac{15e^4}{256}+\frac{45e^6}{1024}\right)\sin 4\phi
-\frac{35e^6}{3072}\sin 6\phi\right].
$$

The standard series used to explain the conversion is

$$
E=FE+k_0\nu\left[A+\frac{(1-T+C)A^3}{6}
+\frac{(5-18T+T^2+72C-58e'^2)A^5}{120}\right],
$$

$$
N=FN+k_0\left[M+\nu\tan\phi\left(\frac{A^2}{2}
+\frac{(5-T+9C+4C^2)A^4}{24}
+\frac{(61-58T+T^2+600C-330e'^2)A^6}{720}\right)\right].
$$

### UPS (ellipsoidal polar stereographic)

UPS uses latitude of origin ±90°, central meridian 0°, `k0 = 0.994`, and
`FE = FN = 2000000 m`. For the northern form, let

$$
t=\tan\left(\frac{\pi}{4}-\frac{\phi}{2}\right)
\left(\frac{1+e\sin\phi}{1-e\sin\phi}\right)^{e/2},\qquad
\rho=\frac{2ak_0t}{\sqrt{(1+e)^{1+e}(1-e)^{1-e}}}.
$$

Then

$$
E=FE+\rho\sin(\lambda),\qquad N=FN-\rho\cos(\lambda).
$$

The southern form mirrors latitude and the northing sign. PROJ applies the
exact EPSG axis/sign conventions for EPSG:32661 and EPSG:32761.

### Projected coordinates and grid nodes

For projected bounding box `(Emin, Nmin, Emax, Nmax)` and grid shape
`(nx, ny)`, projection to the nearest grid node is

$$
i=\operatorname{round}\left(\frac{E-E_{min}}{E_{max}-E_{min}}(n_x-1)\right),
\qquad
j=\operatorname{round}\left(\frac{N_{max}-N}{N_{max}-N_{min}}(n_y-1)\right).
$$

The inverse grid mapping is

$$
E'=E_{min}+\frac{i}{n_x-1}(E_{max}-E_{min}),\qquad
N'=N_{max}-\frac{j}{n_y-1}(N_{max}-N_{min}),
$$

followed by inverse UTM/UPS. For non-degenerate axes, nearest-node
quantization bounds projected error by half a cell diagonal,

$$
\epsilon\leq\frac12\sqrt{\Delta E^2+\Delta N^2}.
$$

An axis with one cell maps to its bounding-box midpoint.

## Projection quality suite

The [generated benchmark overview](docs/projection_quality/overview.md) identifies
exactly which data were loaded and presents every projection, distance and
resolution result with named metrics. The [metric definitions](docs/projection_quality/metric_definitions.md)
give the formulae, units, sampling rules and interpretation for every CSV column.

**The Arctic case is real loaded data:** individual `MMRV` from *Arctic fox Bylot –
Argos tracking* (Movebank study 942774711), with 1,502 fixes from June 2008 to
August 2013, spanning 55.94° longitude at 67.40–72.96°N. The companion RW fixture
contains 170 individuals and 64,489 fixes; this benchmark evaluates one individual.
Its source path, SHA-256, bounds, timestamps and original study metadata are in
[dataset_provenance.json](docs/projection_quality/dataset_provenance.json).
If the companion file is unavailable the script reports omission; there is no
synthetic Arctic replacement. “Migration” is the benchmark label, not a biological
classification of this fox's movements.

**Rubythroat now uses the real `tests/actual_rubythroat.pickle` fixture:**
*Siberian rubythroat tracking from Qinghai, China* (Movebank study 3240092491,
`Luscinia calliope`). The collection has 16 birds and 434 fixes; the benchmark
selects the longest track, `X49996`, with 40 fixes from August 2020 to May 2021,
spanning 99.86–108.89°E and 13.28–37.01°N. The file is gzip-compressed and contains
null geometries with valid WGS 84 `coords_x`/`coords_y`; the benchmark reconstructs
the geometry in memory and records that preparation in its provenance. The old
`rubythroat.pickle` contains cattle and is no longer used in these results.

The separate **synthetic polar** case generates 72 hourly fixes with two longitude
revolutions and three latitude oscillations, entirely above 84°N. Its exact
construction, centres and limitations are documented in the overview.

Candidates include selected UTM/UPS, spherical-mean local Transverse Mercator
(LTMP), Web Mercator, Equidistant Cylindrical, local AEQD and local LAEA. The polar
comparison explicitly includes **UPS, forced UTM, and LTMP**. Forced UTM is a
diagnostic extension outside its official latitude domain.

| Synthetic polar projection | Grid displacement p95 (m) | Consecutive distance MAPE (%) | Random-pair distance MAPE (%) | Local scale error p95 (%) |
| --- | --- | --- | --- | --- |
| UPS | 765.677 | 0.495593 | 0.535793 | 0.577360 |
| Forced UTM, zone 6N | 690.465 | 0.083568 | 0.040850 | 0.296653 |
| LTMP | 749.143 | 0.105076 | 0.063049 | 0.358863 |

Grid displacement is $g_i=d_g(p_i,P^{-1}(S(P(p_i))))$, where $S$ snaps to the
nearest node; p95 is $Q_{0.95}(g)$. Distance MAPE is
$100m^{-1}\sum_k |d_{p,k}-d_{g,k}|/d_{g,k}$, using unsnapped planar distance
against WGS 84 geodesics. Local scale error is
$s_i=100\max(|a_i-1|,|b_i-1|)$ from the Tissot principal scales.
Grid resolution is 1024 **nodes** on the longest axis, with 10% padding per side.
These metrics measure different effects and should not be treated as interchangeable.

UPS's larger distance MAPE follows its intentional scale shrinkage near the pole:
its central scale is 0.994. Forced UTM's scale 0.9996 partly compensates for local
Transverse Mercator expansion on this particular sample. LTMP uses central scale
1 and a different central meridian. The UPS conversion itself inverts accurately;
the error is geometric scale distortion. The overview explains this with
approximate scale formulae, signed bias, and measured ellipsoidal factors.

### Partitioning example

Independent local windows improve both grid accuracy and distance fidelity on
the real Arctic fox and Siberian rubythroat examples. The rule retains fixes
within 50 km of each window's first fix, shares endpoints to preserve every
original movement step, and recentres each window's projection and grid.
Large jumps are retained and flagged: Arctic has 43 windows with 21 oversized
two-fix jumps; rubythroat has 17 windows with 12 oversized jumps.

| Study | Projection | Grid p95 full → partitioned (m) | Grid p95 error reduction | Consecutive distance MAPE full → partitioned (%) | MAPE error reduction |
| --- | --- | --- | --- | --- | --- |
| Rubythroat | UTM | 1713.213 → 405.075 | 76.36% | 0.084832 → 0.035270 | 58.42% |
| Rubythroat | LTMP | 1842.872 → 404.704 | 78.04% | 0.091970 → 0.005186 | 94.36% |
| Arctic fox | UTM | 1359.135 → 25.303 | 98.14% | 0.773398 → 0.038353 | 95.04% |
| Arctic fox | LTMP | 1327.536 → 24.703 | 98.14% | 0.282181 → 0.0000194 | 99.993% |

Reduction means $100(1-M_{partitioned}/M_{full})$ percent. The same original fixes
and consecutive edges are compared; results pool individual errors rather than
averaging window averages. The grid gain uses 1024 nodes per window's longest
axis and costs additional grid work: UTM uses about 21 times as many total nodes
for rubythroat and 55 times for Arctic. The distance gain has no snapping and
isolates projection improvement. This is not an equal-total-budget experiment.

Partitioning is useful for local grids and metric kernels on both example
tracks. Actual inference requires geographic handoffs and suitable overlap/halos;
cross-window distances should use WGS 84 geodesics. Rubythroat has sparse fixes
and a maximum observed step of about 1,614 km: oversized two-fix windows remain
large, so its grid p95 is still about 405 m. These results assess the selected
40-fix bird, not every bird or observation uncertainty in the full study.

```bash
python -m pip install -e '.[quality]'
pytest -q tests/test_crs_quality.py tests/test_public_api.py
.venv/bin/python scripts/generate_projection_quality.py
```

![Grid displacement by resolution](docs/projection_quality/error_by_resolution.png)

![Grid displacement distribution at resolution 1024](docs/projection_quality/error_distribution_1024.png)

![Grid comparison across projections](docs/projection_quality/projection_grid_comparison.png)

![Distance fidelity across projections](docs/projection_quality/distance_fidelity.png)

![Local scale and anisotropy](docs/projection_quality/local_scale_and_anisotropy.png)

![Synthetic polar UPS, forced UTM and LTMP](docs/projection_quality/polar_ups_vs_forced_utm.png)

![Full versus partitioned accuracy](docs/projection_quality/windowing_comparison.png)

Full-precision results are in [roundtrip_metrics.csv](docs/projection_quality/roundtrip_metrics.csv),
[projection_benchmark_metrics.csv](docs/projection_quality/projection_benchmark_metrics.csv),
[distance_fidelity_metrics.csv](docs/projection_quality/distance_fidelity_metrics.csv),
[windowing_metrics.csv](docs/projection_quality/windowing_metrics.csv), and
[window_details.csv](docs/projection_quality/window_details.csv).
