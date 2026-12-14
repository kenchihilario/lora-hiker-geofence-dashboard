<?php
require_once __DIR__.'/../src/Services/ApiService.php';

function site_check(bool $ok,string $message): void { if(!$ok)throw new RuntimeException($message); echo "PASS $message\n"; }

$sites=site_config();
$expected=['phase1_bench','pup','pup_itech','la_mesa_eco_park','pup_mountain_prep','balagbag','mapalad_backup'];
foreach($expected as $id)site_check(isset($sites[$id])&&preg_match('/^[a-z0-9_-]+$/',$id)===1,"site id $id is valid and resolvable");
site_check(array_key_exists('center',$sites['phase1_bench'])&&$sites['phase1_bench']['center']===null&&$sites['phase1_bench']['map_backdrop']==='pup_itech','Phase 1 bench has no site center and uses the ITECH GPX map');
site_check($sites['pup']['display_name']==='Phase 2 · PUP Oval'&&$sites['pup']['map_backdrop']==='pup'&&!empty($sites['pup']['reference_points']),'PUP keeps its map and reference point under the Phase 2 label');
site_check($sites['pup_itech']['display_name']==='Phase 3 · PUP campus walk'&&$sites['pup_itech']['map_backdrop']==='pup','PUP campus walk uses the Phase 3 PUP backdrop without exposing ITECH');
site_check(is_file(__DIR__.'/../public/assets/maps/pup_itech.json')&&is_file(__DIR__.'/../public/assets/maps/pup_itech.geojson'),'PUP campus walk backdrop metadata and vector extract exist');
$map=json_decode(file_get_contents(__DIR__.'/../public/assets/maps/pup.json'),true,512,JSON_THROW_ON_ERROR);
site_check(abs(($sites['pup_itech']['center']['latitude']??0)-(($map['bounds']['north']+$map['bounds']['south'])/2))<0.0000001&&abs(($sites['pup_itech']['center']['longitude']??0)-(($map['bounds']['east']+$map['bounds']['west'])/2))<0.0000001,'PUP campus walk center is the Phase 3 PUP extract bounds midpoint');
site_check(array_key_exists('center',$sites['la_mesa_eco_park'])&&$sites['la_mesa_eco_park']['center']===null&&array_key_exists('map_backdrop',$sites['la_mesa_eco_park'])&&$sites['la_mesa_eco_park']['map_backdrop']===null,'planned La Mesa site has no invented coordinates or backdrop');
foreach(['pup_mountain_prep','balagbag','mapalad_backup'] as $id)site_check(!empty($sites[$id]['archived']),"legacy site $id remains configured and archived");
$visible=site_config_for_dropdown($sites,'pup',[]);
foreach(['pup_mountain_prep','balagbag','mapalad_backup'] as $id)site_check(!isset($visible[$id]),"archived site $id is hidden when unselected and without sessions");
$selected=site_config_for_dropdown($sites,'balagbag',[]);
site_check(isset($selected['balagbag']),'currently selected archived site remains available');
$historical=site_config_for_dropdown($sites,'pup',['mapalad_backup']);
site_check(isset($historical['mapalad_backup']),'archived site with session history remains available');
foreach(['phase1_bench','pup','pup_itech','la_mesa_eco_park'] as $id){$flags=site_record_flags($id);site_check($flags===['is_demo'=>0,'is_rehearsal'=>0],"new study site $id does not become demo or rehearsal data");}
echo "PASS site configuration contracts\n";
