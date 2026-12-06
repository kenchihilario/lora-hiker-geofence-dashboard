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
const router=fs.readFileSync(path.join(root,'public/router.php'),'utf8');
const lines=editor.split(/\r?\n/);
const readFunction=name=>lines.find(line=>line.startsWith(name));
const buildStart=editor.indexOf('function buildBackdropPaths('),buildEnd=editor.indexOf('\nasync function readBackdrop(',buildStart);
const buildDeclaration=editor.slice(buildStart,buildEnd);
const pure=['let backdropWarningShown=false;',readFunction('function warnBackdrop('),readFunction('const project=p=>'),readFunction('const screen=p=>'),readFunction('function validBackdropBounds('),readFunction('async function fetchBackdropJSON('),readFunction('function backdropFitCorners('),readFunction('function backdropLines('),buildDeclaration,readFunction('async function readBackdrop(')].join('\n');
const api=vm.runInNewContext(`(()=>{${pure};return{readBackdrop,buildBackdropPaths,backdropFitCorners};})()`,{view:{lat0:14.598,lon0:121.011,minX:-200,maxX:200,minY:-200,maxY:200},Math,Number,Object,console:{warn(){}}});

(async()=>{
  const bounds={north:14.600,south:14.596,east:121.013,west:121.009};
  const missing=await api.readBackdrop(async()=>({ok:false}), 'pup');
  assert.equal(missing,null);
  const empty=await api.readBackdrop(async url=>({ok:true,json:async()=>url.endsWith('.json')?{bounds}:{type:'FeatureCollection',features:[]}}),'pup');
  assert.equal(empty,null);
  const broken=await api.readBackdrop(async url=>({ok:true,json:async()=>{if(url.endsWith('.geojson'))throw Error('invalid JSON');return{bounds};}}),'pup');
  assert.equal(broken,null);
  console.log('PASS missing, empty, and broken local extracts fall back without throwing');

  const visibilityStart=editor.indexOf('function setBackdropVisibility()'),visibilityEnd=editor.indexOf('\nconst hasCoordinates',visibilityStart),visibilityCode=editor.slice(visibilityStart,visibilityEnd);
  class SvgGroupStub{constructor(){this.attributes=new Set(['hidden']);this.innerHTML='';}toggleAttribute(name,force){if(force)this.attributes.add(name);else this.attributes.delete(name);}hasAttribute(name){return this.attributes.has(name);}}
  const makeVisibilityHarness=fetcher=>{const group=new SvgGroupStub(),toggleLabel={hidden:false},toggle={checked:false,closest:()=>toggleLabel},attribution={hidden:false};const $=selector=>({'#show-map':toggle,'#editor-backdrop':group,'#backdrop-attribution':attribution}[selector]);const ctx={console:{warn(){}},localStorage:{getItem:()=>null},fetch:fetcher,readBackdrop:api.readBackdrop,$};const harness=vm.runInNewContext(`(()=>{let backdrop=null;${visibilityCode};return{loadBackdrop,setBackdropVisibility,getBackdrop:()=>backdrop};})()`,ctx);return{...harness,group,toggle,toggleLabel,attribution};};
  const featureCollection={type:'FeatureCollection',features:[{type:'Feature',properties:{kind:'building'},geometry:{type:'Polygon',coordinates:[[[121.0109,14.5979],[121.0111,14.5979],[121.0111,14.5981],[121.0109,14.5981],[121.0109,14.5979]]]}}]};
  const visibility=makeVisibilityHarness(async url=>({ok:true,json:async()=>url.endsWith('.json')?{bounds}:featureCollection}));
  await visibility.loadBackdrop('pup');
  assert.equal(visibility.toggle.checked,true);assert.ok(visibility.getBackdrop());assert.equal(visibility.group.hasAttribute('hidden'),false,'Show map on removes hidden from the SVG group');
  visibility.toggle.checked=false;visibility.setBackdropVisibility();assert.equal(visibility.group.hasAttribute('hidden'),true,'Show map off puts hidden back on the SVG group');
  const missingVisibility=makeVisibilityHarness(async()=>({ok:false,status:404}));
  await assert.doesNotReject(()=>missingVisibility.loadBackdrop('pup'));
  assert.equal(missingVisibility.getBackdrop(),null);assert.equal(missingVisibility.group.hasAttribute('hidden'),true,'missing map files leave the group hidden');
  console.log('PASS SVG backdrop visibility toggles its hidden attribute; missing maps stay hidden without errors');

  const valid=await api.readBackdrop(async url=>({ok:true,json:async()=>url.endsWith('.json')?{bounds}:{type:'FeatureCollection',features:[{type:'Feature',properties:{kind:'building'},geometry:{type:'Polygon',coordinates:[[[121.0109,14.5979],[121.0111,14.5979],[121.0111,14.5981],[121.0109,14.5981],[121.0109,14.5979]]]}},{type:'Feature',properties:{kind:'road'},geometry:{type:'LineString',coordinates:[[121.0105,14.598],[121.0115,14.598]]}},{type:'Feature',properties:{kind:'water'},geometry:{type:'LineString',coordinates:[[121.030,14.598],[121.031,14.598]]}},{type:'Feature',properties:{kind:'park'},geometry:null}]}}),'pup');
  assert.ok(valid);assert.equal(valid.features.length,3);
  const paths=api.buildBackdropPaths(valid.features);
  assert.match(paths,/class="backdrop-building"/);assert.match(paths,/class="backdrop-road"/);assert.doesNotMatch(paths,/backdrop-water/);assert.equal((paths.match(/<path /g)||[]).length,2);
  console.log('PASS features merge by kind and features outside the current view are skipped');

  assert.deepEqual(JSON.parse(JSON.stringify(api.backdropFitCorners(bounds))),[{latitude:bounds.north,longitude:bounds.west},{latitude:bounds.south,longitude:bounds.east}]);
  assert.ok(editor.includes('if(backdrop)points.push(...backdropFitCorners(backdrop.bounds));'));
  console.log('PASS backdrop bounds are included in the editor fit points');

  assert.ok(page.includes('<g id="editor-backdrop" hidden></g>')&&page.indexOf('id="editor-backdrop"')<page.indexOf('id="editor-grid"'));
  assert.match(page,/assets\/css\/dashboard\.css\?v=20261206-1/);assert.match(page,/assets\/js\/safe-zone\.js\?v=20261206-1/);
  assert.match(router,/\$file=__DIR__\.\$path;if\(\$path!=='\/'&&is_file\(\$file\)\)return false/);
  for(const file of ['public/assets/maps/pup.json','public/assets/maps/pup.geojson','public/assets/maps/balagbag.json','public/assets/maps/balagbag.geojson'])assert.ok(fs.statSync(path.join(root,file)).isFile(),`${file} exists for the static-file route`);
  assert.match(editor,/console\.warn\(`Safe-zone backdrop/);
  assert.match(css,/#editor-svg[^{]*\{[^}]*overflow:\s*hidden/s);
  for(const file of ['public/assets/js/safe-zone.js','public/safe-zone.php','public/assets/css/dashboard.css']){
    const text=fs.readFileSync(path.join(root,file),'utf8');assert.doesNotMatch(text,/https?:\/\/|tile\.openstreetmap\.org|L\.tileLayer/i,`${file} must stay local at runtime`);
  }
  assert.doesNotMatch(tool,/tile\.openstreetmap\.org|tileLayer/i);assert.match(tool,/https:\/\/overpass-api\.de\/api\/interpreter/);
  for(const kind of ['building','path','road','water','pitch','track','park'])assert.match(css,new RegExp(`backdrop-${kind}`));
  assert.match(css,/--svg-css-scale/);assert.match(css,/#editor-poly/);assert.match(css,/#editor-grid text/);assert.match(css,/\.edit-point text/);
  console.log('PASS local SVG hooks and backdrop styles remain; no tile-server URL is present');

  const geoText=fs.readFileSync(path.join(root,'public/assets/js/safe-zone.js'),'utf8'),geoLines=geoText.split(/\r?\n/),buildStart=geoText.indexOf('function buildBackdropPaths('),buildEnd=geoText.indexOf('\nasync function readBackdrop(',buildStart),decls=[geoLines.find(line=>line.startsWith('const project=p=>')),geoLines.find(line=>line.startsWith('const screen=p=>')),geoLines.find(line=>line.startsWith('function backdropLines(')),geoText.slice(buildStart,buildEnd)].join('\n');
  for(const site of ['pup','balagbag']){
    const localFetch=async url=>{assert.match(url,new RegExp(`^assets/maps/${site}\\.(json|geojson)$`));const data=JSON.parse(fs.readFileSync(path.join(root,'public',url),'utf8'));return{ok:true,json:async()=>data};};
    const realBackdrop=await api.readBackdrop(localFetch,site);assert.ok(realBackdrop,`${site} data loads through the editor's real loader`);
    const geo={type:'FeatureCollection',features:realBackdrop.features},meta={bounds:realBackdrop.bounds};
    const loaded={},types={};for(const feature of geo.features){const kind=feature.properties?.kind,type=feature.geometry?.type;loaded[kind]=(loaded[kind]||0)+1;types[type]=(types[type]||0)+1;}
    const view={lat0:meta.bounds.north,lon0:meta.bounds.west,minX:0,maxX:1,minY:0,maxY:1};
    const context=vm.createContext({view,Math,Number,Object});vm.runInContext(`${decls};`,context);
    const project=vm.runInContext('project',context);
    const corners=[project({latitude:meta.bounds.north,longitude:meta.bounds.west}),project({latitude:meta.bounds.south,longitude:meta.bounds.east})];
    view.minX=Math.min(...corners.map(p=>p.x))-30;view.maxX=Math.max(...corners.map(p=>p.x))+30;view.minY=Math.min(...corners.map(p=>p.y))-30;view.maxY=Math.max(...corners.map(p=>p.y))+30;
    const build=vm.runInContext('buildBackdropPaths',context),svgGroup={innerHTML:''};svgGroup.innerHTML=build(geo.features);const markup=svgGroup.innerHTML,drawn={},pathLengths={};
    for(const match of markup.matchAll(/<path class="backdrop-([a-z]+)" fill-rule="evenodd" d="([^"]*)"\/>/g)){const kind=match[1],d=match[2];pathLengths[kind]=d.length;}
    for(const feature of geo.features){const kind=feature.properties?.kind;if(build([feature]))drawn[kind]=(drawn[kind]||0)+1;}
    const firstCoords=feature=>{const g=feature.geometry,c=g.coordinates;if(g.type==='LineString')return c;if(g.type==='MultiLineString')return c[0];if(g.type==='Polygon')return c[0];if(g.type==='MultiPolygon')return c[0][0];return[];};
    const building=geo.features.find(f=>f.properties?.kind==='building'),pathFeature=geo.features.find(f=>f.properties?.kind==='path');
    const screen=vm.runInContext('screen',context),samples={};
    for(const [kind,feature] of [['building',building],['path',pathFeature]]){const coords=firstCoords(feature).slice(0,3).map(([lon,lat])=>screen({longitude:lon,latitude:lat}));samples[kind]=coords;assert.ok(coords.every(p=>p.x>=0&&p.x<=800&&p.y>=0&&p.y<=520),`${site} ${kind} sample coordinates should fall in the viewBox`);}
    console.log(`${site} loaded ${JSON.stringify(loaded)} geometry-types ${JSON.stringify(types)} drawn ${JSON.stringify(drawn)} merged-d-lengths ${JSON.stringify(pathLengths)} sample-screen ${JSON.stringify(samples)}`);
    assert.ok(Object.values(drawn).reduce((a,b)=>a+b,0)>0,`${site} must draw visible features`);
  }
  console.log('PASS real PUP and Balagbag extracts produce visible in-view backdrop paths');
})().catch(error=>{console.error(error);process.exitCode=1;});
