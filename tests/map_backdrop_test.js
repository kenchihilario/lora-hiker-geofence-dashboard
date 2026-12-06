require('./test-preflight.js');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const {spawnSync}=require('node:child_process');
const root=path.resolve(__dirname,'..');
const script=path.join(root,'tools/make_map_backdrop.py');
const editor=fs.readFileSync(path.join(root,'public/assets/js/safe-zone.js'),'utf8');
const page=fs.readFileSync(path.join(root,'public/safe-zone.php'),'utf8');
const css=fs.readFileSync(path.join(root,'public/assets/css/dashboard.css'),'utf8');
const run=(args)=>spawnSync(process.env.PYTHON||'python',[script,...args],{cwd:root,encoding:'utf8'});

const tile=run(['--tile-bounds','2','1','1']);
assert.equal(tile.status,0,tile.stderr);
const bounds=JSON.parse(tile.stdout);
assert.ok(Math.abs(bounds.north-66.51326044311186)<1e-10);
assert.equal(bounds.south,0);assert.equal(bounds.west,-90);assert.equal(bounds.east,0);
console.log('PASS tile edge bounds use standard Web Mercator slippy-map math');

const plan=run(['--plan-only','--center-lat','0','--center-lon','0','--radius-m','1','--zoom','1']);
assert.equal(plan.status,0,plan.stderr);
const parsed=JSON.parse(plan.stdout.slice(plan.stdout.indexOf('{')));
assert.equal(parsed.tile_count,4);assert.deepEqual(parsed.bounds,{north:85.0511287798066,south:-85.0511287798066,west:-180,east:180});
console.log('PASS tile range plan covers the expected zoom-1 world bounds');

const editorLines=editor.split(/\r?\n/);
const declarations=[
  editorLines.find(line=>line.startsWith('const project=p=>')),
  editorLines.find(line=>line.startsWith('const screen=p=>')),
  editorLines.find(line=>line.startsWith('function backdropScreenBox(')),
].join('\n');
assert.ok(declarations.includes('function backdropScreenBox'));
const box=vm.runInNewContext(`(()=>{${declarations};return backdropScreenBox({north:14.61,south:14.59,east:121.02,west:121.00});})()`,{
  view:{lat0:14.6,lon0:121.01,minX:-1000,maxX:1000,minY:-1000,maxY:1000},Math,
});
assert.ok(box.width>0&&box.height>0);assert.ok(Number.isFinite(box.x+box.y+box.width+box.height));
console.log('PASS backdrop NW and SE corners are projected by the editor screen() function');

const fallbackDecl=[
  editorLines.find(line=>line.startsWith('function validBackdropBounds(')),
  editorLines.find(line=>line.startsWith('async function fetchBackdropMetadata(')),
].join('\n');
const fallback=vm.runInNewContext(`(()=>{${fallbackDecl};return fetchBackdropMetadata(async()=>{throw Error('missing JSON');},'assets/maps/pup.json');})()`,{Number});
fallback.then(value=>{
  assert.equal(value,null);
  assert.ok(editor.includes('const metadata=await fetchBackdropMetadata(fetch,`assets/maps/${id}.json`);if(!metadata)return;'));
  assert.ok(editor.includes("group.hidden=true;$('#backdrop-attribution').hidden=true;backdrop=null;"));
  assert.ok(page.includes('id="editor-backdrop" hidden')&&page.includes('id="editor-grid"'));
  console.log('PASS missing map metadata falls back to the plain editor background without surfacing an error');

  for(const file of ['public/assets/js/safe-zone.js','public/safe-zone.php','public/assets/css/dashboard.css','tools/make_map_backdrop.py']){
    const text=fs.readFileSync(path.join(root,file),'utf8');
    assert.doesNotMatch(text,/https?:\/\/|tile\.openstreetmap\.org|L\.tileLayer/i,`${file} must not add a remote map URL`);
  }
  assert.match(css,/--svg-css-scale/);assert.match(css,/#editor-backdrop image/);assert.match(css,/#editor-poly/);assert.match(css,/#editor-grid text/);assert.match(css,/\.edit-point text/);
  console.log('PASS runtime assets contain no remote map URL and retain editor SVG styling hooks');
}).catch(error=>{console.error(error);process.exitCode=1;});
