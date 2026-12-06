require('./test-preflight.js');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.resolve(__dirname,'..');
const editor=fs.readFileSync(path.join(root,'public/assets/js/safe-zone.js'),'utf8');
const page=fs.readFileSync(path.join(root,'public/safe-zone.php'),'utf8');
const css=fs.readFileSync(path.join(root,'public/assets/css/dashboard.css'),'utf8');
const tool=fs.readFileSync(path.join(root,'tools/make_map_extract.py'),'utf8');
const lines=editor.split(/\r?\n/);
const readFunction=name=>lines.find(line=>line.startsWith(name));
const buildStart=editor.indexOf('function buildBackdropPaths('),buildEnd=editor.indexOf('\nasync function readBackdrop(',buildStart);
const buildDeclaration=editor.slice(buildStart,buildEnd);
const pure=[readFunction('const project=p=>'),readFunction('const screen=p=>'),readFunction('function validBackdropBounds('),readFunction('async function fetchBackdropJSON('),readFunction('function backdropFitCorners('),readFunction('function backdropLines('),buildDeclaration,readFunction('async function readBackdrop(')].join('\n');
const api=vm.runInNewContext(`(()=>{${pure};return{readBackdrop,buildBackdropPaths,backdropFitCorners};})()`,{view:{lat0:14.598,lon0:121.011,minX:-200,maxX:200,minY:-200,maxY:200},Math,Number,Object});

(async()=>{
  const bounds={north:14.600,south:14.596,east:121.013,west:121.009};
  const missing=await api.readBackdrop(async()=>({ok:false}), 'pup');
  assert.equal(missing,null);
  const empty=await api.readBackdrop(async url=>({ok:true,json:async()=>url.endsWith('.json')?{bounds}:{type:'FeatureCollection',features:[]}}),'pup');
  assert.equal(empty,null);
  const broken=await api.readBackdrop(async url=>({ok:true,json:async()=>{if(url.endsWith('.geojson'))throw Error('invalid JSON');return{bounds};}}),'pup');
  assert.equal(broken,null);
  console.log('PASS missing, empty, and broken local extracts fall back without throwing');

  const valid=await api.readBackdrop(async url=>({ok:true,json:async()=>url.endsWith('.json')?{bounds}:{type:'FeatureCollection',features:[{type:'Feature',properties:{kind:'building'},geometry:{type:'Polygon',coordinates:[[[121.0109,14.5979],[121.0111,14.5979],[121.0111,14.5981],[121.0109,14.5981],[121.0109,14.5979]]]}},{type:'Feature',properties:{kind:'road'},geometry:{type:'LineString',coordinates:[[121.0105,14.598],[121.0115,14.598]]}},{type:'Feature',properties:{kind:'water'},geometry:{type:'LineString',coordinates:[[121.030,14.598],[121.031,14.598]]}},{type:'Feature',properties:{kind:'park'},geometry:null}]}}),'pup');
  assert.ok(valid);assert.equal(valid.features.length,3);
  const paths=api.buildBackdropPaths(valid.features);
  assert.match(paths,/class="backdrop-building"/);assert.match(paths,/class="backdrop-road"/);assert.doesNotMatch(paths,/backdrop-water/);assert.equal((paths.match(/<path /g)||[]).length,2);
  console.log('PASS features merge by kind and features outside the current view are skipped');

  assert.deepEqual(JSON.parse(JSON.stringify(api.backdropFitCorners(bounds))),[{latitude:bounds.north,longitude:bounds.west},{latitude:bounds.south,longitude:bounds.east}]);
  assert.ok(editor.includes('if(backdrop)points.push(...backdropFitCorners(backdrop.bounds));'));
  console.log('PASS backdrop bounds are included in the editor fit points');

  assert.ok(page.includes('<g id="editor-backdrop" hidden></g>')&&page.indexOf('id="editor-backdrop"')<page.indexOf('id="editor-grid"'));
  assert.match(css,/#editor-svg[^{]*\{[^}]*overflow:\s*hidden/s);
  for(const file of ['public/assets/js/safe-zone.js','public/safe-zone.php','public/assets/css/dashboard.css']){
    const text=fs.readFileSync(path.join(root,file),'utf8');assert.doesNotMatch(text,/https?:\/\/|tile\.openstreetmap\.org|L\.tileLayer/i,`${file} must stay local at runtime`);
  }
  assert.doesNotMatch(tool,/tile\.openstreetmap\.org|tileLayer/i);assert.match(tool,/https:\/\/overpass-api\.de\/api\/interpreter/);
  for(const kind of ['building','path','road','water','pitch','track','park'])assert.match(css,new RegExp(`backdrop-${kind}`));
  assert.match(css,/--svg-css-scale/);assert.match(css,/#editor-poly/);assert.match(css,/#editor-grid text/);assert.match(css,/\.edit-point text/);
  console.log('PASS local SVG hooks and backdrop styles remain; no tile-server URL is present');
})().catch(error=>{console.error(error);process.exitCode=1;});
