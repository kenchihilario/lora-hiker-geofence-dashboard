Trailwatch PUP Oval GPX preparations

SOURCE / BASE FILES

The *_original.gpx files are byte-for-byte copies of the source files. The *_closed.gpx files add one final <trkpt> whose lat/lon exactly match the first point, with no <time>; no existing point was edited.

None of the source GPX files has <metadata><time>. UTC timestamps below are from the first track point (recording start).

phase2_inner_original.gpx — original copy, 87 points, start 2026-12-03 07:45:20 UTC.
phase2_inner_closed.gpx — closed copy, 88 points, start 2026-12-03 07:45:20 UTC.
phase2_outer_original.gpx — original copy, 82 points, start 2026-12-03 07:53:59 UTC.
phase2_outer_closed.gpx — closed copy, 83 points, start 2026-12-03 07:53:59 UTC.
phase3_outer_original.gpx — original copy, 173 points, start 2026-12-03 08:05:56 UTC.
phase3_outer_closed.gpx — closed copy, 174 points, start 2026-12-03 08:05:56 UTC.
phase3_inner_original.gpx — original copy, 115 points, start 2026-12-03 08:21:59 UTC.
phase3_inner_closed.gpx — closed copy, 116 points, start 2026-12-03 08:21:59 UTC.

PRE-SIMPLIFIED / CLEANED OUTPUTS

All outputs below are GPX 1.1 with one track segment, lat/lon-only points, no point times, and matching first/last points. Geometry checks used public/assets/js/safe-zone-geometry.js. “Smallest passing margin” means the smallest tested margin (5, 10, 15, 20 m) where every point from the corresponding *_closed.gpx is inside the generated corridor.

phase2_outer_simplified_3m.gpx — tolerance 3 m; 15 points; maxDeviationMeters 2.6148 m; smallest passing margin 5 m (83/83 original points inside).
phase2_inner_simplified_8m.gpx — tolerance 8 m; 11 points; maxDeviationMeters 5.1504 m; smallest passing margin 5 m (88/88 original points inside).
phase3_inner_simplified_10m.gpx — tolerance 10 m; 9 points; maxDeviationMeters 9.5498 m; smallest passing margin 10 m (116/116 original points inside; at 5 m only 76/116 inside).
phase3_outer_cleaned.gpx — loop-cut intermediate; 170 points; no simplification tolerance or deviation; no passing margin because the unsimplified cleaned track still fails bufferTrackRings at 5, 10, 15 and 20 m.

The three *_simplified_*.gpx outputs produce two valid rings and pass loopGuardState at 5, 10 and 15 m. phase2_outer_simplified_3m.gpx also contains all 83 original points at 20 m, but loopGuardState.safe is false there. The other two simplified outputs pass the loop guard at 20 m as well. For every successful geometry result validateRings returned an empty string (valid).

PHASE 3 OUTER LOOP REMOVAL

Indices below are zero-based in phase3_outer_closed.gpx. Removed-section lengths are haversine metres along the original track arc, including partial segments to the calculated intersections. The first three cuts replace each self-crossing loop with its intersection point:

Segments (164,166): intersection 14.5986571487, 121.0115919436. Removed point 165: 14.5986564, 121.0115925; point 166: 14.5986649, 121.0115976. Removed arc length 2.2506 m.
Segments (70,72): intersection 14.5966046118, 121.0104516335. Removed point 71: 14.5966126, 121.0104198; point 72: 14.5965949, 121.0104520. Removed arc length 8.6043 m.
Segments (58,60): intersection 14.5962935741, 121.0108471034. Removed point 59: 14.5962941, 121.0108465; point 60: 14.5962957, 121.0108486. Removed arc length 0.6610 m.
Start/end overlap (original segments 1,172; after the other cuts the tail segment is 169): closed at intersection 14.5986408853, 121.0114922221. Trimmed start points 0: 14.5986501, 121.0114899 and 1: 14.5986426, 121.0114927 (1.0842 m); trimmed tail point 173: 14.5986501, 121.0114899 (1.0547 m).

No phase3_outer_simplified_<N>m.gpx was created. After cleaning, tolerances 2, 3, 5, 8 and 10 m still make bufferTrackRings fail with: “half-width is too large for this loop: the inner edge collapses. Use a smaller half-width.” At 15 m, buffering returns two rings, but validateRings returns exactly: “Polygon crosses itself. Adjust the vertex order.” Thus no tested tolerance produced a valid zone, so the Phase 3 Outer track is not ready for import. Do not loosen the margin or alter points without reviewing the track first.
