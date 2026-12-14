(() => {
  const q = selector => document.querySelector(selector);
  const picker = q('#node-map-picker');
  const openButton = q('#pin-node-on-map');
  const form = q('#network-node-form');
  const svg = q('#node-map-svg');
  const backdropLayer = q('#node-map-backdrop');
  const zonePath = q('#node-map-safe-zone');
  const referenceLayer = q('#node-map-references');
  const otherNodeLayer = q('#node-map-other-node');
  const draftPin = q('#node-map-current-pin');
  const status = q('#node-map-picker-status');
  const coordinates = q('#node-map-coordinates');
  const useButton = q('#node-map-use');
  const clearButton = q('#node-map-clear');
  const cancelButton = q('#node-map-cancel');
  const namespace = 'http://www.w3.org/2000/svg';
  const finitePoint = point => point && Number.isFinite(Number(point.latitude)) && Number.isFinite(Number(point.longitude));
  const asPoint = point => ({latitude:Number(point.latitude),longitude:Number(point.longitude)});
  const textElement = (tag, text, attrs={}) => {
    const element=document.createElementNS(namespace,tag);
    for(const [key,value] of Object.entries(attrs))element.setAttribute(key,String(value));
    element.textContent=String(text??'');
    return element;
  };
  let frame=null, view=null, draft=null, dragging=false, currentSite=null;

  const request = async path => {
    const response=await fetch(`api/${path}`,{cache:'no-store',headers:{'Accept':'application/json'}});
    const data=await response.json();
    if(!response.ok)throw new Error(data.error||`HTTP ${response.status}`);
    return data;
  };
  const showPickerMessage = message => { status.textContent=message; };
  const setDraft = point => {
    draft=point;
    draftPin.toggleAttribute('hidden',!point);
    if(point){const screen=view.screen(point);draftPin.setAttribute('cx',screen.x);draftPin.setAttribute('cy',screen.y);coordinates.textContent=`Pin: ${point.latitude.toFixed(6)}, ${point.longitude.toFixed(6)} · UNSURVEYED`;}
    else coordinates.textContent='No pin selected.';
    useButton.disabled=false;
  };
  const eventToPoint = event => {
    if(!frame||!view)return null;
    let p;
    const matrix=svg.getScreenCTM?.();
    if(svg.createSVGPoint&&matrix){const point=svg.createSVGPoint();point.x=event.clientX;point.y=event.clientY;const local=point.matrixTransform(matrix.inverse());p={x:local.x,y:local.y};}
    else{const rect=svg.getBoundingClientRect();p={x:(event.clientX-rect.left)*800/(rect.width||800),y:(event.clientY-rect.top)*520/(rect.height||520)};}
    const local={x:view.minX+(p.x-view.offsetX)/view.scale,y:view.minY+(520-p.y-view.offsetY)/view.scale};
    return frame.toLL(local);
  };
  const renderMarker = (layer, point, label, kind) => {
    if(!finitePoint(point))return;
    const xy=view.screen(asPoint(point)),group=textElement('g','',{class:`node-map-marker ${kind}`,transform:`translate(${xy.x} ${xy.y})`});
    group.append(textElement('circle','',{r:7}));
    group.append(textElement('text',label,{x:11,y:4}));
    layer.append(group);
  };
  const openPicker = async () => {
    picker.hidden=false;
    const nodeType=form.elements.node_type.value;
    q('#node-map-picker-title').textContent=`Pin ${nodeType==='BASE_CAMP'?'Base Camp':'Checkpoint'} on map`;
    q('#node-map-svg').toggleAttribute('hidden',false);
    showPickerMessage('Loading the selected site map…');
    useButton.disabled=true;
    try{
      const data=await request('safe-zone');
      const site=data.site||{};currentSite=site;
      if(site.map_backdrop===null||site.map_backdrop===''){
        svg.toggleAttribute('hidden',true);
        showPickerMessage('No offline map is available for this site. Enter coordinates by hand or leave unset.');
        coordinates.textContent='';
        return;
      }
      const mapId=site.map_backdrop||site.id;
      const backdrop=await window.TrailwatchMapBackdrop?.readBackdrop((url,options)=>fetch(url,options),mapId,(file,reason)=>showPickerMessage(`Could not load ${file}: ${reason}`));
      if(!backdrop){svg.toggleAttribute('hidden',true);showPickerMessage(`No offline map is available for ${site.display_name||'this site'}.`);coordinates.textContent='';return;}

      const zone=data.safe_zone;
      const rings=zone?.rings?.length?zone.rings:(zone?.vertices?.length?[zone.vertices]:[]);
      const refs=(data.reference_points||[]).filter(point=>Number(point.is_enabled)!==0&&finitePoint(point));
      const nodes=(data.network_nodes||[]).filter(node=>Number(node.is_enabled)!==0&&finitePoint(node));
      const corners=window.TrailwatchMapBackdrop.backdropFitCorners(backdrop.bounds);
      // Fit the map to its local geography; a stale/off-map node (for example 0,0) must not shrink the campus to a dot.
      const all=[...corners,...rings.flat(),...refs,...(finitePoint(site.center)?[site.center]:[])].filter(finitePoint).map(asPoint);
      if(!all.length)throw new Error('The selected map has no usable bounds.');
      frame=window.TrailGeometry.frame([finitePoint(site.center)?asPoint(site.center):all[0]]);
      const projected=all.map(point=>frame.toXY(point));
      const minX=Math.min(...projected.map(p=>p.x)),maxX=Math.max(...projected.map(p=>p.x)),minY=Math.min(...projected.map(p=>p.y)),maxY=Math.max(...projected.map(p=>p.y));
      const spanX=maxX-minX||1,spanY=maxY-minY||1,pad=30,scale=Math.min((800-pad*2)/spanX,(520-pad*2)/spanY);
      view={minX,maxX,minY,maxY,scale,offsetX:(800-spanX*scale)/2,offsetY:(520-spanY*scale)/2,screen(point){const xy=frame.toXY(point);return{x:(xy.x-minX)*scale+this.offsetX,y:520-((xy.y-minY)*scale+this.offsetY)};}};

      backdropLayer.innerHTML=window.TrailwatchMapBackdrop.buildBackdropPaths(backdrop.features,{project:point=>frame.toXY(point),screen:point=>view.screen(point),view});
      const zoneD=rings.map(ring=>ring.filter(finitePoint).map(point=>view.screen(asPoint(point)))).filter(points=>points.length>=3).map(points=>`M${points.map(p=>`${p.x},${p.y}`).join(' L ')} Z`).join(' ');
      zonePath.setAttribute('d',zoneD);
      referenceLayer.replaceChildren();
      for(const point of refs)renderMarker(referenceLayer,point,point.label||point.code,'reference-pin');
      otherNodeLayer.replaceChildren();
      for(const node of nodes)if(node.node_type!==nodeType)renderMarker(otherNodeLayer,node,node.display_name||node.node_code,node.node_type==='BASE_CAMP'?'base-pin':'checkpoint-pin');
      const saved=nodes.find(node=>node.node_type===nodeType);
      const latText=form.elements.latitude.value.trim(),lonText=form.elements.longitude.value.trim(),lat=Number(latText),lon=Number(lonText);
      setDraft(latText!==''&&lonText!==''&&Number.isFinite(lat)&&Number.isFinite(lon)?{latitude:lat,longitude:lon}:saved&&finitePoint(saved)?asPoint(saved):null);
      showPickerMessage(`${site.display_name||'Selected site'} · click the map to place the pin, then drag to adjust. Coordinates stay unsurveyed until checked.`);
      svg.toggleAttribute('hidden',false);
    }catch(error){svg.toggleAttribute('hidden',true);showPickerMessage(`Map picker unavailable: ${error.message}`);coordinates.textContent='';}
  };

  openButton?.addEventListener('click',openPicker);
  svg?.addEventListener('pointerdown',event=>{
    if(svg.hasAttribute('hidden'))return;
    event.preventDefault();dragging=true;svg.setPointerCapture?.(event.pointerId);
    const point=eventToPoint(event);if(point)setDraft(point);
  });
  svg?.addEventListener('pointermove',event=>{if(!dragging)return;const point=eventToPoint(event);if(point)setDraft(point);});
  svg?.addEventListener('pointerup',event=>{dragging=false;try{svg.releasePointerCapture?.(event.pointerId);}catch{}});
  svg?.addEventListener('pointercancel',()=>{dragging=false;});
  useButton?.addEventListener('click',()=>{
    if(draft){
      form.elements.latitude.value=draft.latitude.toFixed(6);
      form.elements.longitude.value=draft.longitude.toFixed(6);
      form.elements.position_source.value='MAP_PIN';
    }else{
      form.elements.latitude.value='';
      form.elements.longitude.value='';
      form.elements.position_source.value='MANUAL';
    }
    form.elements.position_accuracy_m.value='';
    form.elements.is_verified.checked=false;
    picker.hidden=true;
  });
  clearButton?.addEventListener('click',()=>setDraft(null));
  cancelButton?.addEventListener('click',()=>{picker.hidden=true;});
})();
