(() => {
  const $ = (s) => document.querySelector(s);
  const $$ = (s) => [...document.querySelectorAll(s)];
  const toast = $('#toast');
  let toastTimer;
  let currentMapArgs=null,mapBackdrop=null,mapBackdropSiteId=null,mapBackdropWarningShown=false;
  const notify = (message) => { toast.textContent = message; toast.classList.add('visible'); clearTimeout(toastTimer); toastTimer=setTimeout(()=>toast.classList.remove('visible'),3500); };
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const csrf=()=>document.cookie.split('; ').find(c=>c.startsWith('TRAILWATCH_CSRF='))?.split('=').slice(1).join('=')||'';
  const addLogout=()=>{const host=document.querySelector('.sidebar-bottom');if(!host||host.querySelector('.operator-logout'))return;const form=document.createElement('form');form.className='operator-logout';form.method='post';form.action='logout.php';form.innerHTML=`<input type="hidden" name="csrf_token" value="${csrf()}"><button type="submit">Sign out</button>`;host.append(form);};addLogout();
  const api = async (path, options={}) => { const r=await fetch(`api/${path}`,{cache:'no-store',...options,headers:{'Content-Type':'application/json','X-CSRF-Token':csrf(),...(options.headers||{})}}); const data=await r.json(); if(r.status===401){location.href='login.php';throw new Error(data.error||'Sign in again');} if(!r.ok) throw new Error(data.error||`Request failed (${r.status})`); return data; };
  const timeAgo = (seconds) => seconds == null ? 'No report yet' : seconds < 60 ? `${seconds} sec ago` : `${Math.floor(seconds/60)} min ago`;
  const localTime = (s) => {const date=TrailwatchUtcTime.parseDatabaseUtc(s);return date?date.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'}):'—';};
  const hikerHtml = h => { const state=h.live_state||'LINK_LOST', danger=state==='OFF_TRAIL'||state==='EMERGENCY', battery=h.battery_level==null?'—':`${h.battery_level}%`; const heard=h.last_heard_by||'Unknown'; const cls=state==='SAFE'?'state-safe':danger?'state-danger':'state-lost'; return `<article class="hiker-card"><div class="hiker-card-top"><div class="person"><div class="person-avatar ${danger?'avatar-danger':''}">${esc((h.display_name||h.node_id).slice(0,1))}</div><div><strong>${esc(h.display_name)}</strong><small>${esc(h.node_id)} · Hiker Node</small></div></div><span class="state-pill ${cls}"><i></i>${esc(state.replace('_',' '))}</span></div>${h.sequence_restart_warning?'<p class="sequence-restart-warning" role="alert">sequence restarted: hiker may have rebooted, start a new session</p>':''}<div class="hiker-coord"><span>LAST KNOWN POSITION · ${h.link_state==='LINK_LOST'?'STALE':'CURRENT'}</span><strong>${h.latitude==null?'No position':`${Number(h.latitude).toFixed(5)} / ${Number(h.longitude).toFixed(5)}`}</strong></div><div class="hiker-stats"><div><small>BATTERY</small><strong class="battery ${(h.low_battery||Number(h.battery_level)<20)?'battery-low':''}">${esc(battery)}</strong></div><div><small>LAST REPORT</small><strong>${esc(timeAgo(h.seconds_since_report))} · ${esc(localTime(h.received_at))}</strong></div><div><small>LAST HEARD BY</small><strong>${esc(heard)}</strong></div></div><div class="hiker-foot"><span>GPS ${h.gps_accuracy_m==null?'—':`± ${esc(h.gps_accuracy_m)} m`} · ${esc(h.last_rssi_dbm??'—')} dBm · ${h.gps_valid_fix?'VALID FIX':'NO VALID FIX'}</span><span class="demo-chip">${h.is_rehearsal?'UNSCORED REHEARSAL':(h.is_demo||h.test_mode?'DEMO':'LIVE DATA')}</span></div></article>`; };
  const rowBadge = r => [[r.is_demo,'DEMO'],[r.is_rehearsal,'REHEARSAL'],[r.test_mode,'TEST'],[r.is_bench,'BENCH']].filter(([flag])=>Number(flag)===1).map(([,label])=>`<span class="source-badge">${label}</span>`).join('');
  const eventHtml = e => { const kind=e.event_type||'EVENT', danger=e.severity==='CRITICAL'||kind==='OFF_TRAIL', warning=e.severity==='WARNING'; const cls=danger?'danger':warning?'warning':'neutral'; const meta=e.metadata_json?JSON.parse(e.metadata_json):{}; return `<article class="alert-item ${cls}"><span class="alert-icon">${danger?'!':warning?'!':'i'}</span><div class="alert-copy"><div class="alert-top"><strong>${esc(kind.replaceAll('_',' '))}${rowBadge(e)}</strong><time>${esc(localTime(e.created_at))}</time></div><div class="alert-hiker">${esc(e.node_id||'System')} · ${esc(e.severity)}</div><p>${esc(e.message)}${meta.latitude!=null?` · ${Number(meta.latitude).toFixed(5)}, ${Number(meta.longitude).toFixed(5)}`:''}</p>${e.resolved_at?'<span class="resolved-label">Acknowledged</span>':`<button class="text-action resolve-event" data-event-id="${e.id}">Acknowledge <span>→</span></button>`}</div></article>`; };
  const packetReceptionHtml = p => `<tr><td>${esc(localTime(p.received_at))}</td><td>${esc(p.node_id)} / ${esc(p.sequence_number)} ${rowBadge(p)}</td><td>${esc(p.received_by_node||'—')}</td><td>${p.relay_hop_delay_ms==null?'—':`${esc(p.relay_hop_delay_ms)} ms`}</td><td>${esc(p.route_type||'—')}</td><td>${Number(p.is_duplicate)===1?'Yes':'No'}</td><td>${esc([p.session_label,p.session_phase&&(p.session_phase==='BENCH'?'BENCH':p.session_phase.replace(/^PHASE/,'Phase ')),p.session_design&&`Design ${p.session_design}`,p.session_tester_code,p.session_test_point].filter(Boolean).join(' · ')||'—')}</td><td>${esc(p.intended_class||'—')}</td><td>${esc(p.point_source||'—')}</td><td>${esc(p.classification_matched||'—')}</td></tr>`;
  function calculateMapBounds(points,{paddingRatio=null,minimumWidth=1000,minimumHeight=600}={}) {
    const xs=points.map(point=>point.x),ys=points.map(point=>point.y),minX=Math.min(...xs),maxX=Math.max(...xs),minY=Math.min(...ys),maxY=Math.max(...ys),span=Math.max(maxX-minX,maxY-minY),pad=paddingRatio===null?0:Math.max(35,span*paddingRatio);
    let width=Math.max(maxX-minX+pad*2,minimumWidth),height=Math.max(maxY-minY+pad*2,minimumHeight);
    const aspect=800/470;if(width/height<aspect)width=height*aspect;else height=width/aspect;
    const centerX=(minX+maxX)/2,centerY=(minY+maxY)/2;
    return{minX:centerX-width/2,maxX:centerX+width/2,minY:centerY-height/2,maxY:centerY+height/2,centerX,centerY,width,height};
  }
  function mapViewBounds(allPoints,fitPoints,fitToSite,hasPolygon) {
    return fitToSite&&fitPoints.length?calculateMapBounds(fitPoints,{paddingRatio:.08,minimumWidth:1,minimumHeight:1}):calculateMapBounds(allPoints,{paddingRatio:hasPolygon ? .14 : null,minimumWidth:hasPolygon?1:1000,minimumHeight:hasPolygon?1:600});
  }
  function edgeIndicatorLabel(hiker,center,project) {
    const point=project(hiker),dx=point.x-center.x,dy=point.y-center.y,bearing=(Math.atan2(dx,dy)*180/Math.PI+360)%360,compass=['N','NE','E','SE','S','SW','W','NW'][Math.round(bearing/45)%8];
    return`${hiker.node_id} · ${(Math.hypot(dx,dy)/1000).toFixed(1)} km ${compass}`;
  }
  function mapEdgePoint(target,center,plot) {
    const dx=target.x-center.x,dy=target.y-center.y,tx=dx>0?(plot.right-center.x)/dx:dx<0?(plot.left-center.x)/dx:Infinity,ty=dy>0?(plot.bottom-center.y)/dy:dy<0?(plot.top-center.y)/dy:Infinity,t=Math.min(tx,ty);
    return{x:center.x+dx*t,y:center.y+dy*t};
  }
  function setMapBackdropVisibility(visible) {
    const shown=!!mapBackdrop&&!!visible,group=$('#api-backdrop'),attribution=$('#map-attribution');
    group?.toggleAttribute('hidden',!shown);if(attribution)attribution.hidden=!shown;
  }
  async function loadMapBackdrop(siteId) {
    if(siteId===mapBackdropSiteId)return mapBackdrop;
    mapBackdropSiteId=siteId;mapBackdrop=null;mapBackdropWarningShown=false;
    const group=$('#api-backdrop'),toggle=$('#show-map');group?.toggleAttribute('hidden',true);if(group)group.innerHTML='';
    if(!siteId){if(toggle)toggle.checked=false;setMapBackdropVisibility(false);return null;}
    const loaded=await TrailwatchMapBackdrop.readBackdrop(fetch,siteId,(file,reason)=>{if(!mapBackdropWarningShown){mapBackdropWarningShown=true;console.warn(`Dashboard map backdrop ${reason}: ${file}`);}});
    mapBackdrop=loaded;
    let saved=null;try{saved=localStorage.getItem(`trailwatch-map-visible:${siteId}`);}catch{}
    if(toggle)toggle.checked=!!loaded&&(saved===null||saved==='1');
    setMapBackdropVisibility(!!toggle?.checked);return mapBackdrop;
  }
  function drawZone(zone,hikers,nodes=[],refs=[],site=null,selectedSiteId=null) {
    const svg=$('.trail-map'); if(!svg)return;
    selectedSiteId=selectedSiteId||site?.id||null;currentMapArgs=[zone,hikers,nodes,refs,site,selectedSiteId];
    const polygon=svg.querySelector('#api-zone'), markerLayer=svg.querySelector('#api-markers'), referenceLayer=svg.querySelector('#api-reference-points'),edgeLayer=svg.querySelector('#map-edge-indicators'),backdropGroup=svg.querySelector('#api-backdrop'), grid=svg.querySelector('#map-grid'), north=svg.querySelector('#map-north-scale');
    const rings=Array.isArray(zone?.rings)&&zone.rings.length?zone.rings:(Array.isArray(zone?.vertices)&&zone.vertices.length?[zone.vertices]:[]);const vertices=rings.flat();
    const hasCoordinates=p=>p?.latitude!==null&&p?.latitude!==undefined&&p?.longitude!==null&&p?.longitude!==undefined&&p?.latitude!==''&&p?.longitude!==''&&Number.isFinite(Number(p.latitude))&&Number.isFinite(Number(p.longitude));
    const valid=[...vertices,...hikers,...nodes,...refs,...(site?.center?[site.center]:[])].filter(hasCoordinates),backdropCorners=mapBackdrop?TrailwatchMapBackdrop.backdropFitCorners(mapBackdrop.bounds):[];
    const viewWidth=800,viewHeight=470;svg.setAttribute('viewBox',`0 0 ${viewWidth} ${viewHeight}`);
    const rect=svg.getBoundingClientRect?.()||{width:viewWidth,height:viewHeight},cssScale=Math.min((rect.width||viewWidth)/viewWidth,(rect.height||viewHeight)/viewHeight)||1;svg.style?.setProperty('--svg-css-scale',String(cssScale));
    if(!valid.length&&!mapBackdrop){polygon.setAttribute('d','');markerLayer.innerHTML='';referenceLayer.innerHTML='';edgeLayer.innerHTML='';backdropGroup.innerHTML='';backdropGroup.toggleAttribute('hidden',true);grid.innerHTML='';north.innerHTML='';const label=$('#map-scale-label');if(label)label.textContent='Local metric view · no positioned records';return;}
    const baseCamp=nodes.find(n=>n.node_type==='BASE_CAMP'&&hasCoordinates(n)),origin=(baseCamp&&hasCoordinates(baseCamp)?baseCamp:null)||(hasCoordinates(site?.center)?site.center:null)||(hasCoordinates(vertices[0])?vertices[0]:valid[0]||backdropCorners[0]),lat0=Number(origin.latitude),lon0=Number(origin.longitude),cos=Math.cos(lat0*Math.PI/180);
    const project=p=>({x:(Number(p.longitude)-lon0)*cos*111320,y:(Number(p.latitude)-lat0)*110540});
    const projected=(valid.length?valid:backdropCorners).map(project),hasPolygon=vertices.length>=3,fitToSite=!!(mapBackdrop||hasPolygon)&&!$('#show-all-hikers')?.checked,fitPoints=[...vertices,...backdropCorners].filter(hasCoordinates),fitProjected=fitPoints.map(project);
    const bounds=mapViewBounds(projected,fitProjected,fitToSite,hasPolygon);
    const {minX:viewMinX,minY:viewMinY,centerX,centerY,width,height}=bounds;
    const viewLabel=$('#map-fit-label');if(viewLabel)viewLabel.textContent=fitToSite?'Fit to site':'Wide view · all hikers';
    const plot={left:38,right:762,top:40,bottom:414},plotWidth=plot.right-plot.left,plotHeight=plot.bottom-plot.top;
    const scale=Math.min(plotWidth/width,plotHeight/height),drawWidth=width*scale,drawHeight=height*scale,offsetX=plot.left+(plotWidth-drawWidth)/2,offsetY=plot.top+(plotHeight-drawHeight)/2;
    const x=m=>offsetX+(m-viewMinX)*scale,y=m=>offsetY+drawHeight-(m-viewMinY)*scale;
    const view={minX:viewMinX,maxX:viewMinX+width,minY:viewMinY,maxY:viewMinY+height},screen=p=>{const q=project(p);return{x:x(q.x),y:y(q.y)}};
    backdropGroup.innerHTML=mapBackdrop?TrailwatchMapBackdrop.buildBackdropPaths(mapBackdrop.features,{project,screen,view}):'';setMapBackdropVisibility($('#show-map')?.checked);
    polygon.setAttribute('d',rings.filter(r=>r.length>=3).map(r=>'M'+r.map(project).map(p=>`${x(p.x)},${y(p.y)}`).join(' L ')+' Z').join(' '));
    const outside=hikers.some(h=>h.latitude!=null&&h.live_state==='OFF_TRAIL');polygon.setAttribute('class',outside?'zone-outside':'zone-safe');
    const niceStep=target=>{const power=Math.pow(10,Math.floor(Math.log10(Math.max(target,1)))),n=target/power;return(n<=1?1:n<=2?2:n<=5?5:10)*power;};
    const step=niceStep(Math.max(width,height)/6);let gridMarkup='';
    for(let gx=Math.ceil(viewMinX/step)*step;gx<=viewMinX+width;gx+=step){const px=x(gx);gridMarkup+=`<line x1="${px}" y1="${plot.top}" x2="${px}" y2="${plot.bottom}" vector-effect="non-scaling-stroke"/><text x="${px+3}" y="${plot.bottom-5}">${Math.round(gx)} m</text>`;}
    for(let gy=Math.ceil(viewMinY/step)*step;gy<=viewMinY+height;gy+=step){const py=y(gy);gridMarkup+=`<line x1="${plot.left}" y1="${py}" x2="${plot.right}" y2="${py}" vector-effect="non-scaling-stroke"/><text x="${plot.left+4}" y="${py-3}">${Math.round(gy)} m</text>`;}grid.innerHTML=gridMarkup;
    const canvas=typeof document!=='undefined'?document.createElement('canvas'):null,measureContext=canvas?.getContext?.('2d')||null;
    const measureLabel=(value,fontPx)=>{if(!measureContext)return Array.from(value).length*fontPx*.72+3;const family=typeof getComputedStyle==='function'?getComputedStyle(svg).fontFamily:'sans-serif';measureContext.font=`700 ${fontPx}px ${family}`;return measureContext.measureText(value).width+3;};
    const marker=(p,label,kind,detail='')=>{const q=project(p),px=x(q.x),py=y(q.y),layout=TrailwatchMapLabels.layout(label,{x:px,y:py,width:viewWidth,height:viewHeight,scale:cssScale,fontPx:11,measureText:measureLabel});return `<g class="local-marker ${kind}" transform="translate(${px} ${py})"><circle r="7" vector-effect="non-scaling-stroke"/><text x="${layout.textX}" y="${layout.baseline}" text-anchor="${layout.anchor}" style="font-size:${layout.fontSize}px">${esc(layout.display)}</text><title>${esc(label)}${detail?` · ${esc(detail)}`:''}</title></g>`;};
    markerLayer.innerHTML=hikers.filter(h=>Number(h.is_enabled)!==0&&hasCoordinates(h)).map(h=>{const age=timeAgo(h.seconds_since_report),when=h.received_at?`${localTime(h.received_at)} · ${age}`:'No report';const type=h.link_state==='LINK_LOST'?'lost-marker':h.live_state==='OFF_TRAIL'?'outside-marker':'inside-marker';return marker(h,h.node_id,type,h.link_state==='LINK_LOST'?`Last report ${when} · heard by ${h.last_heard_by||'unknown node'}`:h.live_state);}).join('')+nodes.filter(n=>Number(n.is_enabled)!==0&&hasCoordinates(n)).map(n=>marker(n,`${n.display_name}${n.is_verified?'':' · UNSURVEYED'}`,n.node_type==='BASE_CAMP'?'base-marker':'checkpoint-marker',n.is_verified?'':'UNSURVEYED')).join('');
    const centerScreen={x:x(centerX),y:y(centerY)};edgeLayer.innerHTML=fitToSite?hikers.filter(h=>Number(h.is_enabled)!==0&&hasCoordinates(h)).map(h=>{const q=project(h);if(q.x>=view.minX&&q.x<=view.maxX&&q.y>=view.minY&&q.y<=view.maxY)return'';const edge=mapEdgePoint({x:x(q.x),y:y(q.y)},centerScreen,plot),right=edge.x>=plot.right-2,left=edge.x<=plot.left+2,anchor=right?'end':left?'start':'middle',labelX=edge.x+(right?-8:left?8:0),labelY=Math.max(plot.top+14,Math.min(plot.bottom-4,edge.y-7));return`<g class="map-edge-indicator"><circle cx="${edge.x}" cy="${edge.y}" r="5"/><text x="${labelX}" y="${labelY}" text-anchor="${anchor}">${esc(edgeIndicatorLabel(h,{x:centerX,y:centerY},project))}</text></g>`;}).join(''):'';
    const unplaced=nodes.filter(n=>Number(n.is_enabled)!==0&&!hasCoordinates(n)).map(n=>`${n.display_name} · position unset`);if(unplaced.length)markerLayer.innerHTML+=`<text class="map-unplaced" x="48" y="76">${esc(unplaced.join(' · '))}</text>`;
    referenceLayer.innerHTML=refs.filter(r=>Number(r.is_enabled)!==0&&hasCoordinates(r)).map(r=>marker(r,`${r.label}${r.unsurveyed?' · UNSURVEYED':''}${Number(r.is_demo)?' (DEMO)':''}`,`reference-${String(r.point_type).toLowerCase()}`)).join('');
    const scaleMeters=niceStep(105/scale),scalePx=scaleMeters*scale,scaleX=58,scaleY=450;
    north.innerHTML=`<path d="M 755 78 L 765 48 L 775 78 Z"/><text x="765" y="43" text-anchor="middle">N</text><line x1="${scaleX}" y1="${scaleY}" x2="${scaleX+scalePx}" y2="${scaleY}" vector-effect="non-scaling-stroke"/><text x="${scaleX}" y="${scaleY-8}">${Math.round(scaleMeters)} m</text>`;
    const scaleLabel=$('#map-scale-label');if(scaleLabel)scaleLabel.textContent=`Local frame · origin ${lat0.toFixed(5)}, ${lon0.toFixed(5)} · ${zone?.name||'no safe zone set'}${zone?.version?` v${zone.version}`:''}`;
  }
  function renderConnections(status){ const get=k=>(status.components||[]).find(c=>c.component===k)||{}; const base=get('BASE_CAMP'),bridge=get('SERIAL_BRIDGE'),checkpoint=get('CHECKPOINT'),db=get('DATABASE'); const label=(v)=>v.state||'UNKNOWN'; const bridgeDate=TrailwatchUtcTime.parseDatabaseUtc(bridge.last_seen_at),checkpointDate=TrailwatchUtcTime.parseDatabaseUtc(checkpoint.last_seen_at),bridgeAge=bridgeDate?Math.max(0,Math.floor((Date.now()-bridgeDate.getTime())/60000)):null; const els=$$('.connection strong'); if(els[0])els[0].innerHTML=`<i class="status-dot ${label(base)==='ONLINE'?'green':'gray'}"></i> ${esc(label(base))} <em>· Reported by API</em>`; if(els[1])els[1].innerHTML=`<i class="status-dot ${label(bridge)==='ONLINE'?'green':'gray'}"></i> last reported ${esc(label(bridge))} <em>· heartbeat ${bridgeAge===null?'not recorded':`${bridgeAge} min ago`}</em>`; if(els[2])els[2].innerHTML=`<i class="status-dot ${label(checkpoint)==='ONLINE'?'green':'gray'}"></i> ${esc(label(checkpoint))} <em>· ${esc(checkpointDate?timeAgo(Math.max(0,(Date.now()-checkpointDate.getTime())/1000)):'No heartbeat')}</em>`; if(els[3])els[3].innerHTML=`<i class="status-dot ${label(db)==='ONLINE'?'green':'gray'}"></i> ${esc(label(db))} <em>· API connection</em>`; }
  async function refresh() {
    try {
      const st = await api('status');
      const checkLine=$('#database-check-inline'),statusHasError=!!st.live_demo_count_error;
      if(checkLine){checkLine.hidden=false;checkLine.textContent=`Active database: ${st.active_database} · records flagged demo/rehearsal/test: ${st.demo_row_count}`;checkLine.classList.toggle('api-error',statusHasError);checkLine.classList.toggle('database-error',statusHasError);checkLine.setAttribute('role',statusHasError?'alert':'status');}
      const bridge=(st.components||[]).find(component=>component.component==='SERIAL_BRIDGE')||{},bridgeOnline=bridge.state==='ONLINE';
      const stormAvailability=$('#storm-availability'),stormButton=$('#storm-button'),cancelStormButton=$('#cancel-storm-button');
      if(stormAvailability)stormAvailability.textContent=bridgeOnline?'Serial bridge is reporting.':'Unavailable until the serial bridge reports in.';
      if(stormButton)stormButton.disabled=!bridgeOnline;
      if(cancelStormButton)cancelStormButton.disabled=!bridgeOnline;
      const benchBanner=$('#bench-session-banner');if(benchBanner)benchBanner.hidden=!(st.active_mode==='LIVE'&&st.bench_session_enabled);
      const [hs, ev, z, phase, packetLog, session] = await Promise.all([api('hikers'), api('events?limit=8'), api('safe-zone'), api('settings/phase-mode'), api('logs/packets?limit=20'), api('test-sessions/active')]);
      const sessionBanner=$('#no-active-session'),sessionRequired=session.session_schema_available===true&&!session.active_session;if(sessionBanner){sessionBanner.hidden=!sessionRequired;if(sessionRequired)sessionBanner.textContent=`NO ACTIVE SESSION · Bridge uplinks for ${session.site_name||session.site_id} will be rejected with HTTP 409. Start a test session in Settings.`;}
      const hikers = hs.hikers || [];
      const cards = $('#hiker-cards'), eventList = $('#api-events'), counter = $('.alert-counter');
      if (cards) cards.innerHTML = hikers.map(hikerHtml).join('') || `<p class="empty">${st.active_mode==='LIVE'?'No hikers registered.':'No configured hikers.'}</p>`;
      if (eventList) eventList.innerHTML = (ev.events || []).map(eventHtml).join('') || '<p class="empty">No events recorded.</p>';
      if (counter) counter.textContent = `${(ev.events || []).filter(item => !item.resolved_at && ['WARNING','CRITICAL'].includes(item.severity)).length} ACTIVE`;
      const packetRows=$('#packet-log-rows'); if(packetRows) packetRows.innerHTML=(packetLog.packets||[]).map(packetReceptionHtml).join('')||'<tr><td colspan="10" class="empty">No packet receptions recorded.</td></tr>';
      const phaseLabel=$('#dashboard-phase-mode'); if(phaseLabel){const mode=phase.phase_mode||'PHASE1';phaseLabel.textContent=`${mode==='PHASE2'?'Phase 2':mode.replace('PHASE','Phase ')} active`;phaseLabel.dataset.phaseMode=mode;}
      const noZone=$('#no-safe-zone');if(noZone)noZone.hidden=!!z.safe_zone;
      const selectedSiteId=z.selected_site||z.site?.id||null,backdropId=z.site?.map_backdrop===null?null:(z.site?.map_backdrop||selectedSiteId);await loadMapBackdrop(backdropId);
      drawZone(z.safe_zone, hikers, z.network_nodes || [], z.reference_points || [],z.site,selectedSiteId);
      renderConnections(st);
      const demo = st.active_mode==='DEMO';
      const visibleFlags=TrailwatchSourceFlags.labels([...hikers,...(ev.events||[]),...(packetLog.packets||[])]);
      if(Number(st.demo_row_count)>0&&!visibleFlags.length)visibleFlags.push('FLAGGED DATA');
      const age = $('#data-age'), mode = $('#data-mode-tag'), state = $('#data-state'), errorBox = $('#api-error');
      const label=(demo?'DEMO / SIMULATION MODE':'LIVE DATABASE')+(visibleFlags.length?` · ${visibleFlags.join(' / ')} DATA`:'' );if(state)state.textContent=demo?'DEMO DATA':'LIVE DATABASE';if(mode)mode.textContent=label;
      const top=$('#top-mode-indicator'),banner=$('#main-mode-banner'),detail=$('#mode-banner-detail'),box=$('#demo-banner'),title=$('#dashboard-title');if(top){top.textContent=demo?'DEMO / SIMULATION':'LIVE';top.className=`mode-indicator ${demo?'mode-demo':'mode-live'}`;}if(banner)banner.textContent=label;if(detail)detail.textContent=demo?'Simulation records only. No radio delivery or real hiker status is implied.':(visibleFlags.length?'Flagged records are present in the live database. Review the red database check below.':'Separate live database. Demo, rehearsal, and test packets are rejected.');if(box)box.className=`demo-banner ${demo?'mode-demo':'mode-live'}`;if(title)title.textContent=demo?'Demo / simulation overview':'Live monitoring';document.title=`${st.active_mode} · Trailwatch · Operations`;
      if(checkLine){checkLine.classList.toggle('api-error',!!st.live_demo_count_error);checkLine.classList.toggle('database-error',!!st.live_demo_count_error);}
      if (age) age.textContent = `Updated ${new Date().toLocaleTimeString()}`;
      if (errorBox) errorBox.hidden = true;
    } catch (err) {
      const errorBox = $('#api-error'), mode = $('#data-mode-tag'), state = $('#data-state');
      const sessionBanner=$('#no-active-session');if(sessionBanner)sessionBanner.hidden=true;
      const isLive=document.body?.dataset.activeMode==='LIVE';
      if (errorBox) { errorBox.hidden = false; errorBox.textContent = `API unavailable: ${err.message}. ${isLive?'LIVE database status could not be confirmed. No demo data is substituted.':'Only explicitly labelled illustrative demo data is shown.'}`; }
      if (mode) mode.textContent = isLive?'LIVE · API OFFLINE':'DEMO FALLBACK';
      if (state) state.textContent = 'API OFFLINE';
      const checkLine=$('#database-check-inline');if(checkLine&&isLive){checkLine.hidden=false;checkLine.textContent='LIVE database status unavailable. No demo data is substituted.';checkLine.classList.add('database-error');checkLine.setAttribute('role','alert');}
    }
  }
  $('#refresh-demo')?.addEventListener('click',()=>refresh().then(()=>notify('Dashboard refreshed from local API.')));
  $('#show-map')?.addEventListener('change',()=>{try{if(mapBackdropSiteId)localStorage.setItem(`trailwatch-map-visible:${mapBackdropSiteId}`,$('#show-map').checked?'1':'0');}catch{}setMapBackdropVisibility($('#show-map').checked);if(currentMapArgs)drawZone(...currentMapArgs);});
  $('#show-all-hikers')?.addEventListener('change',()=>{const label=$('#map-fit-label');if(label)label.textContent=$('#show-all-hikers').checked?'Wide view · all hikers':'Fit to site';if(currentMapArgs)drawZone(...currentMapArgs);});
  $('#storm-button')?.addEventListener('click',async()=>{const node=prompt('Enter Hiker Node ID (for example H1), or type ALL:');if(!node)return;const payload=node.toUpperCase()==='ALL'?{all:true}:{node_id:node.trim()};if(!confirm(`Arm STORM · TURN BACK for ${node.toUpperCase()}? It will repeat in reply slots after uplinks until received or cancelled.`))return;try{const r=await api('commands/storm-turn-back',{method:'POST',body:JSON.stringify({...payload,base_id:'BASE'})});notify(`Armed ${r.campaigns.length} campaign(s). Waiting for the next uplink.`);}catch(e){notify(`Campaign not armed: ${e.message}`);}});
  $('#cancel-storm-button')?.addEventListener('click',async()=>{const node=prompt('Enter Hiker Node ID to cancel, or type ALL:');if(!node)return;const payload=node.toUpperCase()==='ALL'?{all:true}:{node_id:node.trim()};if(!confirm(`Cancel active storm turn-back campaign(s) for ${node.toUpperCase()}?`))return;try{const r=await api('commands/storm-turn-back/cancel',{method:'POST',body:JSON.stringify(payload)});notify(`Cancelled ${r.cancelled_count} campaign(s).`);}catch(e){notify(`Could not cancel campaign: ${e.message}`);}});
  document.addEventListener('click',async e=>{const b=e.target.closest('.resolve-event');if(!b)return;if(!confirm('Acknowledge this dashboard event? The original event record will be retained.'))return;try{await api(`events/${b.dataset.eventId}/resolve`,{method:'POST',body:JSON.stringify({resolved_by:'local-operator'})});await refresh();notify('Event acknowledged.');}catch(err){notify(`Could not acknowledge: ${err.message}`);}});
  async function initSitePicker(){const sel=$('#site-select');if(!sel)return;try{const data=await api('sites');sel.innerHTML=(data.sites||[]).map(s=>`<option value="${esc(s.id)}" ${s.id===data.selected_site?'selected':''}>${esc(s.display_name)}${s.is_rehearsal?' · UNSCORED REHEARSAL':''}</option>`).join('');sel.addEventListener('change',async()=>{try{await api('settings/site',{method:'POST',body:JSON.stringify({site_id:sel.value})});location.reload();}catch(e){notify(e.message);}});}catch(e){notify(`Site settings unavailable: ${e.message}`);}}
  window.addEventListener('resize',()=>{if(currentMapArgs)drawZone(...currentMapArgs);});
  initSitePicker();refresh(); setInterval(refresh,5000);
})();
