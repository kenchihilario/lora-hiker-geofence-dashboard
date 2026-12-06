(() => {
  const kinds = ['building','path','road','water','pitch','track','park'];
  const backdropLines = geometry => {
    const coordinates=geometry?.coordinates;
    if(!Array.isArray(coordinates))return [];
    if(geometry.type==='LineString')return [coordinates];
    if(geometry.type==='MultiLineString'||geometry.type==='Polygon')return coordinates;
    if(geometry.type==='MultiPolygon')return coordinates.flat();
    return [];
  };
  const validBounds = metadata => {
    const bounds=metadata?.bounds;
    return !!bounds&&[bounds.north,bounds.south,bounds.east,bounds.west].every(value=>Number.isFinite(Number(value)))&&Number(bounds.north)>Number(bounds.south)&&Number(bounds.east)>Number(bounds.west);
  };
  async function fetchJSON(fetcher,url,warn){
    try{
      const response=await fetcher(url,{cache:'no-store'});
      if(!response?.ok){warn(url,`load failed${response?.status?` (HTTP ${response.status})`:''}`);return null;}
      try{return await response.json();}catch{warn(url,'could not parse');return null;}
    }catch{warn(url,'load failed');return null;}
  }
  async function readBackdrop(fetcher,id,warn=()=>{}){
    if(!/^[a-z0-9_-]+$/.test(id))return null;
    const [metadata,extract]=await Promise.all([fetchJSON(fetcher,`assets/maps/${id}.json`,warn),fetchJSON(fetcher,`assets/maps/${id}.geojson`,warn)]);
    if(!validBounds(metadata)){warn(`assets/maps/${id}.json`,'has invalid bounds');return null;}
    if(extract?.type!=='FeatureCollection'||!Array.isArray(extract.features)){warn(`assets/maps/${id}.geojson`,'has invalid feature data');return null;}
    const features=extract.features.filter(feature=>kinds.includes(feature?.properties?.kind)&&backdropLines(feature.geometry).some(line=>Array.isArray(line)&&line.length>=2&&line.every(point=>Array.isArray(point)&&point.length>=2&&Number.isFinite(Number(point[0]))&&Number.isFinite(Number(point[1])))));
    if(!features.length)warn(`assets/maps/${id}.geojson`,'contains zero drawable features');
    return features.length?{bounds:metadata.bounds,features}:null;
  }
  function buildBackdropPaths(features,{project,screen,view}){
    const paths=Object.fromEntries(kinds.map(kind=>[kind,[]]));
    for(const feature of features||[]){
      const kind=feature?.properties?.kind;if(!paths[kind])continue;
      const geometry=feature.geometry,lines=backdropLines(geometry).filter(line=>Array.isArray(line)&&line.length>=2&&line.every(point=>Array.isArray(point)&&point.length>=2&&Number.isFinite(Number(point[0]))&&Number.isFinite(Number(point[1]))));
      if(!lines.length)continue;
      const projected=lines.flatMap(line=>line.map(([longitude,latitude])=>project({longitude:Number(longitude),latitude:Number(latitude)})));
      if(!projected.length||projected.some(point=>!Number.isFinite(point.x)||!Number.isFinite(point.y)))continue;
      const xs=projected.map(point=>point.x),ys=projected.map(point=>point.y);
      if(Math.max(...xs)<view.minX||Math.min(...xs)>view.maxX||Math.max(...ys)<view.minY||Math.min(...ys)>view.maxY)continue;
      const closed=['Polygon','MultiPolygon'].includes(geometry.type),d=lines.map(line=>{
        const coordinates=line.map(([longitude,latitude])=>screen({longitude:Number(longitude),latitude:Number(latitude)}));
        if(coordinates.length<2)return '';
        return `M${coordinates.map(point=>`${point.x},${point.y}`).join(' L ')}${closed?' Z':''}`;
      }).filter(Boolean).join(' ');
      if(d)paths[kind].push(d);
    }
    return kinds.filter(kind=>paths[kind].length).map(kind=>`<path class="backdrop-${kind}" fill-rule="evenodd" d="${paths[kind].join(' ')}"/>`).join('');
  }
  function backdropFitCorners(bounds){return bounds?[{latitude:Number(bounds.north),longitude:Number(bounds.west)},{latitude:Number(bounds.south),longitude:Number(bounds.east)}]:[];}
  window.TrailwatchMapBackdrop=Object.freeze({readBackdrop,buildBackdropPaths,backdropFitCorners});
})();
