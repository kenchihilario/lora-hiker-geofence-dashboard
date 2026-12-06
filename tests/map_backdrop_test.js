require('./test-preflight.js');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.resolve(__dirname,'..');
const editor=fs.readFileSync(path.join(root,'public/assets/js/safe-zone.js'),'utf8');
const dashboard=fs.readFileSync(path.join(root,'public/assets/js/dashboard.js'),'utf8');
const page=fs.readFileSync(path.join(root,'public/index.php'),'utf8');
const safePage=fs.readFileSync(path.join(root,'public/safe-zone.php'),'utf8');
const css=fs.readFileSync(path.join(root,'public/assets/css/dashboard.css'),'utf8');
const shared=fs.readFileSync(path.join(root,'public/assets/js/map-backdrop.js'),'utf8');
const tool=fs.readFileSync(path.join(root,'tools/make_map_extract.py'),'utf8');
const router=fs.readFileSync(path.join(root,'public/router.php'),'utf8');
const sharedContext=vm.createContext({window:{},Math,Number,Object,console:{warn(){}}});vm.runInContext(shared,sharedContext);
const api=sharedContext.window.TrailwatchMapBackdrop;
const bounds={north:14.600,south:14.596,east:121.013,west:121.009};
const featureCollection={type:'FeatureCollection',features:[
  {type:'Feature',properties:{kind:'building'},geometry:{type:'Polygon',coordinates:[[[121.0109,14.5979],[121.0111,14.5979],[121.0111,14.5981],[121.0109,14.5981],[121.0109,14.5979]]]}},
  {type:'Feature',properties:{kind:'road'},geometry:{type:'LineString',coordinates:[[121.0105,14.598],[121.0115,14.598]]}},
  {type:'Feature',properties:{kind:'water'},geometry:{type:'LineString',coordinates:[[121.030,14.598],[121.031,14.598]]}},
  {type:'Feature',properties:{kind:'park'},geometry:null}
]};
const validFetch=async url=>({ok:true,json:async()=>url.endsWith('.json')?{bounds}:featureCollection});

(async()=>{
  const missing=await api.readBackdrop(async()=>({ok:false,status:404}),'pup');assert.equal(missing,null);
  const empty=await api.readBackdrop(async url=>({ok:true,json:async()=>url.endsWith('.json')?{bounds}:{type:'FeatureCollection',features:[]}}),'pup');assert.equal(empty,null);
  const broken=await api.readBackdrop(async url=>({ok:true,json:async()=>{if(url.endsWith('.geojson'))throw Error('invalid JSON');return{bounds};}}),'pup');assert.equal(broken,null);
  console.log('PASS shared loader handles missing, empty, and broken local extracts without throwing');

  class SvgGroupStub{constructor(){this.attributes=new Set(['hidden']);this.innerHTML='';}toggleAttribute(name,force){if(force)this.attributes.add(name);else this.attributes.delete(name);}hasAttribute(name){return this.attributes.has(name);}}
  const group=new SvgGroupStub(),toggle={checked:false},attribution={hidden:true};
  const visibilityStart=dashboard.indexOf('function setMapBackdropVisibility('),visibilityEnd=dashboard.indexOf('\n  function drawZone(',visibilityStart),visibilityCode=dashboard.slice(visibilityStart,visibilityEnd);
  const dashboardContext=vm.createContext({Math,Number,Object,fetch:validFetch,localStorage:{getItem:()=>null},console:{warn(){}},TrailwatchMapBackdrop:api,$:selector=>({'#api-backdrop':group,'#show-map':toggle,'#map-attribution':attribution}[selector])});
  const visibility=vm.runInContext(`(()=>{let mapBackdrop=null,mapBackdropSiteId=null,mapBackdropWarningShown=false;${visibilityCode};return{loadMapBackdrop,setMapBackdropVisibility,getBackdrop:()=>mapBackdrop};})()`,dashboardContext);
  await visibility.loadMapBackdrop('pup');assert.ok(visibility.getBackdrop());assert.equal(toggle.checked,true);assert.equal(group.hasAttribute('hidden'),false,'loaded dashboard backdrop removes hidden from SVG group');
  visibility.setMapBackdropVisibility(false);assert.equal(group.hasAttribute('hidden'),true,'turning Show map off restores hidden on the SVG group');
  visibility.setMapBackdropVisibility(true);assert.equal(group.hasAttribute('hidden'),false,'turning Show map on removes hidden from SVG group');
  const missingGroup=new SvgGroupStub(),missingToggle={checked:false},missingAttribution={hidden:false},missingContext=vm.createContext({Math,Number,Object,fetch:async()=>({ok:false,status:404}),localStorage:{getItem:()=>null},console:{warn(){}},TrailwatchMapBackdrop:api,$:selector=>({'#api-backdrop':missingGroup,'#show-map':missingToggle,'#map-attribution':missingAttribution}[selector])});
  const missingDashboard=vm.runInContext(`(()=>{let mapBackdrop=null,mapBackdropSiteId=null,mapBackdropWarningShown=false;${visibilityCode};return{loadMapBackdrop,getBackdrop:()=>mapBackdrop};})()`,missingContext);
  await assert.doesNotReject(()=>missingDashboard.loadMapBackdrop('pup'));assert.equal(missingDashboard.getBackdrop(),null);assert.equal(missingGroup.hasAttribute('hidden'),true);assert.equal(missingToggle.checked,false);
  console.log('PASS dashboard SVG visibility uses the hidden attribute; missing files leave the backdrop hidden without errors');

  const projectionContext=vm.createContext({Math,Number,Object,view:{lat0:14.598,lon0:121.011,minX:-200,maxX:200,minY:-200,maxY:200}});
  vm.runInContext(`${editor.split(/\r?\n/).find(line=>line.startsWith('const project=p=>'))};${editor.split(/\r?\n/).find(line=>line.startsWith('const screen=p=>'))};`,projectionContext);
  const project=vm.runInContext('project',projectionContext),screen=vm.runInContext('screen',projectionContext),testView=projectionContext.view;
  const samplePaths=api.buildBackdropPaths(featureCollection.features,{project,screen,view:testView});
  assert.match(samplePaths,/class="backdrop-building"/);assert.match(samplePaths,/class="backdrop-road"/);assert.doesNotMatch(samplePaths,/backdrop-water/);assert.equal((samplePaths.match(/<path /g)||[]).length,2);
  console.log('PASS shared renderer merges visible kinds and skips features outside the current view');

  const helperStart=dashboard.indexOf('  function calculateMapBounds('),helperEnd=dashboard.indexOf('  function setMapBackdropVisibility(',helperStart),helpers=dashboard.slice(helperStart,helperEnd);
  const viewFns=vm.runInNewContext(`(()=>{${helpers};return{calculateMapBounds,mapViewBounds,edgeIndicatorLabel,mapEdgePoint};})()`,{Math});
  const sitePoints=[{x:-220,y:-180},{x:220,y:180}],fitBounds=viewFns.calculateMapBounds(sitePoints,{paddingRatio:.08,minimumWidth:1,minimumHeight:1}),farHiker={x:0,y:20000},siteCenter={x:0,y:0};
  assert.ok(farHiker.y>fitBounds.maxY,'a hiker 20 km away is outside fit-to-site bounds');
  const wide=viewFns.mapViewBounds([...sitePoints,farHiker],sitePoints,false,true),wideLegacy=viewFns.calculateMapBounds([...sitePoints,farHiker],{paddingRatio:.14,minimumWidth:1,minimumHeight:1});
  assert.deepEqual(wide,wideLegacy,'Show all hikers uses the legacy wide bounds');assert.ok(wide.maxY>fitBounds.maxY*10,'wide view expands to include the distant hiker');
  const bearings=[['N',0,1000],['NE',1000,1000],['E',1000,0],['SE',1000,-1000],['S',0,-1000],['SW',-1000,-1000],['W',-1000,0],['NW',-1000,1000]];
  for(const [direction,x,y] of bearings){const label=viewFns.edgeIndicatorLabel({node_id:'H1',x,y},siteCenter,h=>({x:h.x,y:h.y}));assert.ok(label.endsWith(` ${direction}`),`${direction} bearing`);}
  assert.equal(viewFns.edgeIndicatorLabel({node_id:'H2',x:0,y:20100},siteCenter,h=>({x:h.x,y:h.y})),'H2 · 20.1 km N');
  console.log('PASS fit-to-site keeps a 20 km hiker outside, all-hikers restores the legacy bounds, and all compass bearings render');

  assert.ok(page.includes('<g id="api-backdrop" hidden></g>')&&page.indexOf('id="map-background"')<page.indexOf('id="api-backdrop"')&&page.indexOf('id="api-backdrop"')<page.indexOf('id="map-grid"'));
  assert.ok(page.includes('id="show-map"')&&page.includes('id="show-all-hikers"')&&page.includes('id="map-attribution"'));
  assert.match(page,/assets\/js\/map-backdrop\.js\?v=20261206-1/);assert.match(page,/dashboard\.css\?v=20261206-2/);assert.match(page,/dashboard\.js\?v=20261206-1/);
  assert.match(safePage,/assets\/js\/map-backdrop\.js\?v=20261206-1/);
  assert.match(editor,/TrailwatchMapBackdrop\.readBackdrop/);assert.match(editor,/TrailwatchMapBackdrop\.buildBackdropPaths/);
  assert.match(router,/\$file=__DIR__\.\$path;if\(\$path!=='\/'&&is_file\(\$file\)\)return false/);
  for(const file of ['public/assets/maps/pup.json','public/assets/maps/pup.geojson','public/assets/maps/balagbag.json','public/assets/maps/balagbag.geojson'])assert.ok(fs.statSync(path.join(root,file)).isFile(),`${file} exists for the static-file route`);
  for(const file of ['public/assets/js/map-backdrop.js','public/assets/js/dashboard.js','public/assets/js/safe-zone.js','public/index.php','public/safe-zone.php','public/assets/css/dashboard.css']){const text=fs.readFileSync(path.join(root,file),'utf8');assert.doesNotMatch(text,/https?:\/\/|tile\.openstreetmap\.org|L\.tileLayer/i,`${file} stays offline`);}
  assert.doesNotMatch(tool,/tile\.openstreetmap\.org|tileLayer/i);assert.match(tool,/https:\/\/overpass-api\.de\/api\/interpreter/);
  for(const kind of ['building','path','road','water','pitch','track','park'])assert.match(css,new RegExp(`backdrop-${kind}`));
  assert.match(css,/--svg-css-scale/);assert.match(css,/#editor-poly/);assert.match(css,/#api-zone/);assert.match(css,/#map-edge-indicators text[^}]*paint-order:\s*stroke/);
  console.log('PASS dashboard markup order, cache-busted assets, shared styles, attribution, and offline source contract');

  const realEditorLines=editor.split(/\r?\n/),realProject=realEditorLines.find(line=>line.startsWith('const project=p=>')),realScreen=realEditorLines.find(line=>line.startsWith('const screen=p=>'));
  for(const site of ['pup','balagbag']){
    const localFetch=async url=>{assert.match(url,new RegExp(`^assets/maps/${site}\\.(json|geojson)$`));const data=JSON.parse(fs.readFileSync(path.join(root,'public',url),'utf8'));return{ok:true,json:async()=>data};};
    const real=await api.readBackdrop(localFetch,site);assert.ok(real,`${site} extract loads via the shared loader`);
    const loaded={},types={};for(const feature of real.features){const kind=feature.properties?.kind,type=feature.geometry?.type;loaded[kind]=(loaded[kind]||0)+1;types[type]=(types[type]||0)+1;}
    const view={lat0:real.bounds.north,lon0:real.bounds.west,minX:0,maxX:1,minY:0,maxY:1},ctx=vm.createContext({view,Math,Number,Object});vm.runInContext(`${realProject};${realScreen};`,ctx);
    const projectFn=vm.runInContext('project',ctx),screenFn=vm.runInContext('screen',ctx),corners=api.backdropFitCorners(real.bounds).map(projectFn),fit=api.backdropFitCorners(real.bounds).map(projectFn),fitBounds=calculateRealBounds(fit);
    view.minX=fitBounds.minX;view.maxX=fitBounds.maxX;view.minY=fitBounds.minY;view.maxY=fitBounds.maxY;
    const paths=api.buildBackdropPaths(real.features,{project:projectFn,screen:screenFn,view}),drawn={},lengths={};
    for(const match of paths.matchAll(/<path class="backdrop-([a-z]+)" fill-rule="evenodd" d="([^"]*)"\/>/g))lengths[match[1]]=match[2].length;
    for(const feature of real.features)if(api.buildBackdropPaths([feature],{project:projectFn,screen:screenFn,view})){const kind=feature.properties.kind;drawn[kind]=(drawn[kind]||0)+1;}
    const sampleCoords=feature=>{const g=feature.geometry,c=g.coordinates,ring=g.type==='LineString'?c:g.type==='MultiLineString'?c[0]:g.type==='Polygon'?c[0]:c[0][0];return ring.slice(0,3).map(([longitude,latitude])=>screenFn({longitude,latitude}));};
    const building=real.features.find(f=>f.properties.kind==='building'),pathFeature=real.features.find(f=>f.properties.kind==='path'),samples={building:sampleCoords(building),path:sampleCoords(pathFeature)};
    for(const points of Object.values(samples))assert.ok(points.every(point=>point.x>=0&&point.x<=800&&point.y>=0&&point.y<=520),`${site} sample coordinates inside viewBox`);
    assert.ok(Object.values(drawn).reduce((sum,count)=>sum+count,0)>0,`${site} has features inside fit view`);
    console.log(`${site} loaded=${JSON.stringify(loaded)} geometry=${JSON.stringify(types)} drawn=${JSON.stringify(drawn)} pathLengths=${JSON.stringify(lengths)} samples=${JSON.stringify(samples)}`);
  }
  console.log('PASS real PUP and Balagbag extracts load, draw in-view features, and project sample points inside 800×520');
})().catch(error=>{console.error(error);process.exitCode=1;});

function calculateRealBounds(points){
  const xs=points.map(p=>p.x),ys=points.map(p=>p.y),minX=Math.min(...xs),maxX=Math.max(...xs),minY=Math.min(...ys),maxY=Math.max(...ys),span=Math.max(maxX-minX,maxY-minY),pad=Math.max(35,span*.08);
  let width=Math.max(maxX-minX+pad*2,1),height=Math.max(maxY-minY+pad*2,1);const aspect=800/470;if(width/height<aspect)width=height*aspect;else height=width/aspect;
  const centerX=(minX+maxX)/2,centerY=(minY+maxY)/2;return{minX:centerX-width/2,maxX:centerX+width/2,minY:centerY-height/2,maxY:centerY+height/2};
}
