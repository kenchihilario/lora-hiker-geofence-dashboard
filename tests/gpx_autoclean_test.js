require('./test-preflight.js');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const geometry=require('../public/assets/js/safe-zone-geometry.js');

const p=(x,y)=>({latitude:14.8+y/110540,longitude:121+x/(Math.cos(14.8*Math.PI/180)*111320)});
const overlap=[p(0,0),p(100,0),p(100,80),p(0,80),p(-2,40),p(5,-1)];
const overlapResult=geometry.cleanLoopTrack(overlap);
assert.equal(overlapResult.closed,true);
assert.equal(overlapResult.points[0].latitude,overlapResult.points.at(-1).latitude);
assert.equal(overlapResult.points[0].longitude,overlapResult.points.at(-1).longitude);
assert.equal(overlapResult.removed[0].type,'start-end-overlap');
assert.ok(overlapResult.removed[0].arcLengthM<=15);
assert.ok(overlapResult.trimmedStartPoints>0&&overlapResult.trimmedEndPoints>0);
for(const width of [5,10,15]){
  const rings=geometry.bufferTrackRings(overlapResult.points,width);
  assert.equal(rings.closed,true);
  assert.equal(rings.rings.length,2);
  assert.equal(geometry.validateRings(rings.rings),'');
  assert.equal(geometry.loopGuardState(rings.rings).safe,true);
}
console.log('PASS end-overlap is cut at its intersection and closes to valid, guarded corridors at 5, 10, and 15 m');

const smallKink=[p(0,0),p(50,50),p(52,52),p(50,52),p(52,48),p(100,0)];
const kinkResult=geometry.cleanLoopTrack(smallKink);
assert.equal(kinkResult.closed,false);
assert.equal(kinkResult.removed.length,1);
assert.equal(kinkResult.removed[0].type,'kink');
assert.ok(kinkResult.removed[0].arcLengthM<15);
assert.deepEqual(kinkResult.removed[0].segments,[1,3]);
assert.equal(kinkResult.maxShiftM,0);
console.log(`PASS small kink is removed and reported (${kinkResult.removed[0].arcLengthM.toFixed(2)} m)`);

const figure8=[p(-50,-50),p(50,50),p(-50,50),p(50,-50),p(-50,-50)];
const largeResult=geometry.cleanLoopTrack(figure8);
assert.match(largeResult.error,/segments 0 and 2.*above the 15 m auto-clean limit/);
assert.equal(largeResult.removed.length,0);
console.log('PASS large figure-eight is retained and returns a segment/arc-length error');

const simple=[p(0,0),p(100,0),p(100,80),p(0,80),p(0,0)];
const simpleResult=geometry.cleanLoopTrack(simple);
assert.deepEqual(simpleResult.points,simple);
assert.deepEqual(simpleResult.removed,[]);
assert.equal(simpleResult.closed,true);
console.log('PASS already-clean closed loop is unchanged');

const open=[p(0,0),p(30,0),p(60,10)];
const openResult=geometry.cleanLoopTrack(open);
assert.deepEqual(openResult.points,open);
assert.deepEqual(openResult.removed,[]);
assert.equal(openResult.closed,false);
console.log('PASS open non-loop track is unchanged');
assert.equal(geometry.needsLoopCleaning(open),false);
assert.equal(geometry.needsLoopCleaning(overlap),true);
assert.equal(geometry.needsLoopCleaning(smallKink),true);
console.log('PASS loop-cleaning trigger is limited to near-closed tracks or self-crossings');

function readTrackFrom(relative){
  const xml=fs.readFileSync(path.join(__dirname,'../data/gpx',relative),'utf8');
  return [...xml.matchAll(/<trkpt[^>]*lat="([^"]+)"[^>]*lon="([^"]+)"/g)].map(m=>({latitude:Number(m[1]),longitude:Number(m[2])}));
}
const readTrack=filename=>readTrackFrom(filename);
function importAtTenMeters(points){
  const cleaned=geometry.cleanLoopTrack(points);let lastError='';
  for(const tolerance of [null,2,3,5,8,10]){
    try{
      const simplified=tolerance===null?{points:cleaned.points,maxDeviationMeters:0}:geometry.simplifyTrack(cleaned.points,tolerance);
      const corridor=geometry.bufferTrackRings(simplified.points,10),invalid=geometry.validateRings(corridor.rings),guard=geometry.loopGuardState(corridor.rings);
      if(!invalid&&guard.safe)return{cleaned,corridor,simplified,tolerance};
      lastError=invalid||'loop guard failed';
    }catch(error){lastError=error.message;}
  }
  return{cleaned,error:lastError};
}
const realTracks=[
  ['2026-12-03_15-45_Thu - Inner.gpx',5],
  ['2026-12-03_15-53_Thu - Outer.gpx',2],
  ['2026-12-03_16-21_Thu - Phase 3 Inner.gpx',8]
];
for(const [filename,expectedTolerance] of realTracks){
  const result=importAtTenMeters(readTrack(filename));
  assert.ok(result.corridor,`${filename}: ${result.error}`);
  assert.equal(result.corridor.closed,true,filename);
  assert.equal(result.corridor.rings.length,2,filename);
  assert.equal(geometry.validateRings(result.corridor.rings),'',filename);
  assert.equal(geometry.loopGuardState(result.corridor.rings).safe,true,filename);
  assert.equal(result.tolerance,expectedTolerance,filename);
  console.log(`PASS ${filename} imports safely at 10 m with tolerance ${result.tolerance} m; max deviation ${result.simplified.maxDeviationMeters.toFixed(2)} m`);
}

const outer=importAtTenMeters(readTrack('2026-12-03_16-05_Thu - Phase 3 Outer.gpx'));
assert.equal(outer.corridor,undefined);
assert.equal(outer.error,'Polygon crosses itself. Adjust the vertex order.');
console.log(`PASS Phase 3 Outer remains rejected: ${outer.error}`);
const cleanedOuter=readTrackFrom('pup/phase3_outer_cleaned.gpx');
assert.throws(()=>geometry.bufferTrackRings(cleanedOuter,5),{message:'half-width is too large for this loop: the inner edge collapses. Use a smaller half-width.'});
console.log('PASS the previously loop-cut Phase 3 Outer still reports its exact 5 m inner-edge-collapse error');
