<?php
// Keep real coordinates only when supplied/surveyed. Null means the operator must configure it.
return [
    'phase1_bench' => [
        'id' => 'phase1_bench', 'display_name' => 'Phase 1 · Bench (Base Camp and Hiker Node side by side)',
        'center' => null, 'zoom' => 16, 'center_status' => 'Bench test site; uses the ITECH GPX map backdrop, with no site center configured.',
        'map_backdrop' => 'pup_itech', 'reference_points' => [],
        'network_nodes' => ['BASE' => null, 'CHK' => null],
    ],
    'pup' => [
        'id' => 'pup', 'display_name' => 'Phase 2 · PUP Oval',
        'center' => null, 'zoom' => 16, 'center_status' => 'PLACEHOLDER — confirm campus center',
        'map_backdrop' => 'pup',
        'reference_points' => [[
            'code' => 'PUP_OVAL_PIN', 'label' => 'PUP Oval Google Maps pin (user-provided, unverified)', 'point_type' => 'OTHER',
            'latitude' => 14.598126, 'longitude' => 121.0120373, 'unsurveyed' => true,
        ]],
        'network_nodes' => ['BASE' => null, 'CHK' => null],
    ],
    'pup_itech' => [
        'id' => 'pup_itech', 'display_name' => 'Phase 3 · PUP campus walk',
        'center' => ['latitude' => 14.597523, 'longitude' => 121.01120675], 'zoom' => 17,
        'center_status' => 'Center derived from the Phase 3 PUP map extract bounds; not surveyed.',
        'map_backdrop' => 'pup', 'reference_points' => [],
        'network_nodes' => ['BASE' => null, 'CHK' => null],
    ],
    'la_mesa_eco_park' => [
        'id' => 'la_mesa_eco_park', 'display_name' => 'Phase 4 · La Mesa Eco Park, Quezon City (planned)',
        'center' => null, 'zoom' => 16,
        'center_status' => 'Planned site; add a GPX track or bounded map extract before setting a center.',
        'map_backdrop' => null, 'reference_points' => [],
        'network_nodes' => ['BASE' => null, 'CHK' => null],
    ],
    'pup_mountain_prep' => [
        'id' => 'pup_mountain_prep', 'display_name' => 'PUP Mountain Prep (Demo)',
        'center' => null, 'zoom' => 16,
        'center_status' => 'UNSCORED REHEARSAL — PUP coordinates are not surveyed; configure a center or import a GPX track.',
        'terrain_profile' => 'mountain',
        'is_demo' => true, 'is_rehearsal' => true,
        'archived' => true, 'map_backdrop' => null,
        'reference_points' => [],
        'network_nodes' => ['BASE' => null, 'CHK' => null],
    ],
    'balagbag' => [
        'id' => 'balagbag', 'display_name' => 'Mt. Balagbag',
        'archived' => true, 'map_backdrop' => 'balagbag',
        'center' => ['latitude' => 14.8243087, 'longitude' => 121.1804131], 'zoom' => 16,
        'center_status' => 'Peak reference supplied by operator',
        'reference_points' => [[
            'code' => 'PEAK', 'label' => 'Peak · 770 m', 'point_type' => 'PEAK',
            'latitude' => 14.8243087, 'longitude' => 121.1804131,
        ],[
            'code' => 'USER_PIN', 'label' => 'Google Maps place pin (user-provided, unsurveyed)', 'point_type' => 'OTHER',
            'latitude' => 14.8239931, 'longitude' => 121.1795801, 'unsurveyed' => true,
        ]],
        'network_nodes' => ['BASE' => null, 'CHK' => null],
    ],
    'mapalad_backup' => [
        'id' => 'mapalad_backup', 'display_name' => 'Mt. Mapalad (backup)',
        'archived' => true, 'map_backdrop' => null,
        'center' => null, 'zoom' => 16,
        'center_status' => 'BACKUP SITE — coordinates and route are not configured.',
        'reference_points' => [],
        'network_nodes' => ['BASE' => null, 'CHK' => null],
    ],
];
