const sheet=$('#studio'), audio=$('#local-audio')
let repeat=0, original, graph, screenName
function panel(title,body){
 screenName=title
 sheet.innerHTML='<button style="float:right" onclick="sheet.close()">Закрыть</button><h2>'+esc(title)+'</h2>'+body
 if(!sheet.open)sheet.showModal()
 sheet.scrollTop=0
}
function mixes(pool){
 const top=pool.filter(t=>state.opens[t.id]).sort((a,b)=>state.opens[b.id]-state.opens[a.id])
 const daily=[...pool].sort((a,b)=>dailyRank(a)-dailyRank(b))
 return [['На повторе',top],['Микс дня',daily],['Открытия недели',daily.filter(t=>!state.opens[t.id])]].map(([name,list])=>list.length?section(name,list.slice(0,5).map(t=>row(t)).join('')):'').join('')
}
function dailyRank(t){
 return Math.sin(parseInt(t.id.slice(0,7),16)+Math.floor(Date.now()/86400000))
}
const resolveIds=ids=>ids.map(byTrack).filter(Boolean)
function collections(){
 const recent=resolveIds(state.options.history||[])
 return (state.options.lists||[]).map((l,i)=>section(esc(l.name),'<button class="secondary-btn" onclick="startList('+i+')">Слушать</button> <button onclick="playlist('+i+')">Изменить</button>'+resolveIds(l.ids).map(t=>row(t)).join(''))).join('')+(recent.length?section('Недавно прослушанное',recent.slice(0,10).map(t=>row(t)).join('')):'')
}
function startList(i){
 playbackQueue=resolveIds(state.options.lists[i].ids)
 original=null
 playTrack(playbackQueue[0],true)
}
function playlist(i){
 const lists=state.options.lists||=[]
 const l=lists[i]||{ids:[],name:''}
 panel('Плейлист','<input id="listname" style="padding:12px;width:100%;color:#111" placeholder="Название" maxlength="80" value="'+esc(l.name)+'">'+[...new Set([...resolveIds(l.ids),...state.tracks])].map(t=>'<label><input type="checkbox" value="'+esc(t.id)+'" '+(l.ids.includes(t.id)?'checked':'')+'> '+esc(t.title+' · '+t.artists)+'</label>').join('')+'<button class="primary" id="commit">Сохранить</button>')
 $('#commit').onclick=()=>{
 const name=$('#listname').value.trim()
 if(!name)return
 const ids=$$('#studio input:checked').map(el=>el.value)
 const updated=[...(state.options.lists||[])]
 updated[i??updated.length]={name,ids}
 state.options.lists=updated;save();render();sheet.close();showPage('library')
 }
}
const now=$('#now')
const symbols={
 collapse:'<path d="m3 8 9 9 9-9"/>',
 more:'<path stroke-width="3.5" d="M4 12h.01M12 12h.01M20 12h.01"/>',
 play:'<path fill="currentColor" d="M6 3.5 20 12 6 20.5Z"/>',
 pause:'<path stroke-width="4.6" stroke-linecap="butt" d="M7.5 3v18M16.5 3v18"/>',
 forward:'<path fill="currentColor" d="M4 4 17 12 4 20Z"/><path stroke-width="3" d="M19 4v16"/>',
 fav:'<path d="M12 21C9 18 2 13 2 8a5.5 5.5 0 0 1 10-3 5.5 5.5 0 0 1 10 3c0 5-7 10-10 13Z"/>',
 dislike:'<circle cx="12" cy="12" r="10"/><path d="m5 5 14 14"/>',
 share:'<path d="M8 9H4v13h16V9h-4M12 15V2m-4 4 4-4 4 4"/>',
 queue:'<path d="M2 5h20M2 11h20M2 17h10"/><path fill="currentColor" d="M17 15v6l5-3Z"/>',
 devices:'<rect x="13" y="3" width="9" height="18" rx="1.5"/><path d="M9 4H2v13h7m-4 4h4m-2-4v4m9-14h3"/><circle cx="17.5" cy="15" r="2.5"/>'
}
symbols.prev='<g transform="translate(24 0) scale(-1 1)">'+symbols.forward+'</g>'
const glyph=(name,fill=false)=>'<svg aria-hidden="true" viewBox="0 0 24 24" fill="'+(fill?'currentColor':'none')+'" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">'+symbols[name]+'</svg>'
for(const id of ['collapse','more','prev','forward','dislike','share'])$('#'+id).innerHTML=glyph(id)
$('#sc-next').innerHTML=glyph('forward')
$('#collapse').onclick=()=>now.close()
$('#expand-mini').onclick=full
$('#forward').onclick=()=>$('#sc-next').click()
$('#prev').onclick=previous
try{navigator.mediaSession.setActionHandler('previoustrack',previous)}catch{}
function previous(){
 const i=playbackQueue.findIndex(t=>t.id===activeTrack?.id)
 if(i>0)playTrack(playbackQueue[i-1],true)
 else audio.currentTime=0
}
function full(){
 if(!activeTrack)return
 if(!now.open)now.showModal()
 updateProgress()
}
function refreshPlayer(){
 const t=activeTrack
 $('#album').textContent=t.album||'Моя медиатека'
 $('.meta strong').textContent=t.title
 $('.meta span').textContent=t.artists.join(', ')
 $('#player-title').innerHTML='<b>'+esc(t.title)+'</b><small>'+esc(t.artists.join(', '))+'</small>'
 now.style.removeProperty('--cover')
 for(const slot of [$('.artbox'),$('#mini-cover')]){
  slot.replaceChildren()
  if(!t.artwork)continue
  const img=new Image()
  img.alt=''
  img.onerror=()=>img.remove()
  if(slot.matches('.artbox'))img.onload=()=>{
   if(activeTrack===t)now.style.setProperty('--cover','url('+JSON.stringify(img.src)+')')
  }
  img.src=t.artwork
  slot.append(img)
 }
 ratings()
 $('#prev').disabled=playbackQueue.findIndex(x=>x.id===t.id)<=0
 $('#forward').disabled=!nextTrack()
}
function ratings(){
 const liked=state.likes.includes(activeTrack.id)
 $('#fav').innerHTML=glyph('fav',liked)
 $('#fav').setAttribute('aria-pressed',liked)
 $('#dislike').setAttribute('aria-pressed',(state.options.dislikes||[]).includes(activeTrack.id))
}
function rate(like){
 const id=activeTrack.id, likes=state.likes, dislikes=state.options.dislikes||[]
 const toggle=xs=>xs.includes(id)?xs.filter(x=>x!==id):[...xs,id]
 state.likes=like?toggle(likes):likes.filter(x=>x!==id)
 state.options.dislikes=like?dislikes.filter(x=>x!==id):toggle(dislikes)
 ratings();save();render()
}
$('#fav').onclick=()=>rate(true)
$('#dislike').onclick=()=>rate(false)
const clock=sec=>Math.floor(sec/60)+':'+String(Math.floor(sec%60)).padStart(2,'0')
function updateProgress(){
 const duration=Number.isFinite(audio.duration)?audio.duration:activeTrack?.duration||0
 const time=audio.currentTime||0
 const fraction=duration?Math.min(time/duration,1):0
 const seek=$('#seek')
 seek.disabled=!Number.isFinite(audio.duration)||!duration
 seek.value=fraction*1000
 for(const el of [seek,$('#player')])el.style.setProperty('--played',fraction*100+'%')
 $('#elapsed').textContent=clock(time)
 $('#remaining').textContent=duration?'−'+clock(Math.max(0,Math.ceil(duration-time))):'−:−−'
 seek.setAttribute('aria-valuetext',clock(time)+' из '+clock(duration))
 for(const b of [$('#toggle'),$('#mini-toggle')]){
  const mode=audio.paused?'play':'pause'
  if(b.dataset.mode===mode)continue
  b.dataset.mode=mode
  b.innerHTML=glyph(mode)
  b.setAttribute('aria-label',audio.paused?'Воспроизвести':'Пауза')
 }
}
$('#seek').oninput=e=>{
 if(Number.isFinite(audio.duration))audio.currentTime=e.target.value*audio.duration/1000
 updateProgress()
}
$('#toggle').onclick=$('#mini-toggle').onclick=()=>{
 if(!audio.paused)return audio.pause()
 $('#audio-error').textContent=''
 audio.play().catch(()=>$('#audio-error').textContent='Не удалось воспроизвести трек.')
}
new MutationObserver(()=>$('#now-error').textContent=$('#audio-error').textContent)
 .observe($('#audio-error'),{childList:true})
for(const event of ['timeupdate','play','pause','durationchange','emptied','ended'])audio.addEventListener(event,updateProgress)
function menu(){
 panel('Воспроизведение',
 '<button id="mix">Перемешать · '+(original?'вкл':'выкл')+'</button>'+
 '<button id="loop">Повтор · '+['выкл','всё','трек'][repeat]+'</button>'+
 '<button onclick="settings()">Звук</button><button id="stop">Остановить</button><h3>Очередь</h3>'+
 playbackQueue.map((x,i)=>'<button class="q" data-index="'+i+'">'+(activeTrack.id===x.id?'▶ ':'')+esc(x.title+' · '+x.artists.join(', '))+'</button>').join(''))
 for(const b of $$('#studio .q'))b.onclick=()=>{sheet.close();playTrack(playbackQueue[b.dataset.index],true)}
 $('#stop').onclick=()=>{sheet.close();now.close();$('#close-player').click()}
 $('#loop').onclick=()=>{repeat=(repeat+1)%3;queueChanged()}
 $('#mix').onclick=()=>{
  if(original){playbackQueue=original;original=null}
  else{
   original=[...playbackQueue]
   playbackQueue=[activeTrack,...original.filter(t=>t.id!==activeTrack.id).sort(()=>Math.random()-.5)]
  }
  queueChanged()
 }
}
function queueChanged(){
 $('#sc-next').disabled=$('#forward').disabled=!nextTrack()
 $('#prev').disabled=playbackQueue.findIndex(x=>x.id===activeTrack.id)<=0
 menu()
}
$('#more').onclick=menu
const airplay=typeof audio.webkitShowPlaybackTargetPicker==='function'
$('#output').innerHTML=glyph(airplay?'devices':'queue')
$('#output').setAttribute('aria-label',airplay?'Выбрать устройство AirPlay':'Очередь')
$('#output').onclick=()=>airplay?audio.webkitShowPlaybackTargetPicker():menu()
$('#share').onclick=async()=>{
 const text=activeTrack.artists.join(', ')+' — '+activeTrack.title
 try{
  if(navigator.share)await navigator.share({text})
  else{await navigator.clipboard.writeText(text);panel('Название скопировано',esc(text))}
 }catch(e){if(e.name!=='AbortError')panel('Поделиться',esc(text))}
}
const hz=[31,62,125,250,500,1000,2000,4000,8000,16000]
const curves={
 'По умолчанию':hz.map(()=>0),
 'Хип-хоп':[5,5,3,1,-1,-1,1,2,3,2],
 'Рэп':[4,3,2,-1,-2,2,3,2,1,1],
 'Trap':[6,5,1,-1,-2,0,1,3,4,3],
 'Усиление басов':[5,4,3,2,1,0,0,0,0,0],
 'Глубокий бас':[7,6,2,0,-1,0,0,0,0,0],
 'Электронная музыка':[4,4,1,-1,-2,0,2,3,4,4],
 'Рок':[4,3,1,-1,-2,1,3,4,3,2],
 'Поп':[-1,1,2,3,3,2,1,0,1,2],
 'Джаз':[2,2,1,2,-1,-1,0,1,3,3],
 'Вокал':[-3,-2,-1,1,3,4,3,2,0,-1],
 'Акустика':[2,1,1,2,2,1,2,3,2,1],
 'Ночной режим':[-5,-4,-2,0,1,2,2,0,-2,-4]
}
function sound(){
 return state.options.sound||={enabled:false,bands:[...curves['По умолчанию']],volume:100,bass:0,pre:0,balance:0,mono:false,mode:0,custom:[]}
}
function applySound(){
 const s=sound()
 if(!graph&&!s.enabled)return
 if(!graph){
 const ctx=new AudioContext(), source=ctx.createMediaElementSource(audio)
 const filters=hz.map(f=>new BiquadFilterNode(ctx,{type:'peaking',frequency:f,Q:1.41}))
 const bass=new BiquadFilterNode(ctx,{type:'lowshelf',frequency:130})
 const gain=ctx.createGain(), channels=ctx.createGain(), pan=ctx.createStereoPanner()
 channels.channelCountMode='explicit'
 const limiter=new DynamicsCompressorNode(ctx,{threshold:-2,knee:0,ratio:20,attack:.002,release:.15})
 const compressor=ctx.createDynamicsCompressor()
 ;[...filters,bass,channels,pan,compressor,gain,limiter,ctx.destination].reduce((a,b)=>a.connect(b),source)
 graph={ctx,filters,bass,gain,channels,pan,compressor,limiter}
 }
 const {ctx,filters,bass,gain,channels,pan,compressor,limiter}=graph
 ctx.resume().catch(()=>{})
 const set=(p,v)=>p.setTargetAtTime(s.enabled?v:0,ctx.currentTime,.025)
 filters.forEach((f,i)=>set(f.gain,s.bands[i]))
 set(bass.gain,s.bass)
 set(pan.pan,s.balance/100)
 channels.channelCount=s.enabled&&s.mono?1:2
 compressor.threshold.value=s.mode?-22:0
 compressor.ratio.value=s.enabled&&s.mode?3:1
 limiter.ratio.value=s.enabled?20:1
 gain.gain.setTargetAtTime(s.enabled?s.volume/100*10**((s.pre+[0,-6,0,3][s.mode])/20):1,ctx.currentTime,.025)
}
audio.addEventListener('play',applySound)
function settings(){
 const s=sound()
 const slider=(key,label,min,max,val)=>`<label>${label} <output>${val}</output><input type="range" min="${min}" max="${max}" data-key="${key}" value="${val}"></label>`
 panel('Настройки',`${themes.picker()}<p>Spotyk 0.10.0 · Личная медиатека Telegram</p><a style="color:#42e686" href="/api/backup" download>Скачать резервную копию метаданных</a><label>Восстановить в пустую базу<input type="file" accept=".json" onchange="restoreFile(this.files[0])"></label>
 <label><input id="discover" type="checkbox" ${state.options.discover?'checked':''}> Открывать новое в медиатеке</label><p>Если выключено, на главной будут только выбранные артисты.</p>
 <h3>Звук</h3><label><input type="checkbox" id="enabled" ${s.enabled?'checked':''}> Обработка звука и эквалайзер</label>
 <p>На iPhone обработка может прерываться при блокировке. Для стандартного плеера отключи её и перезапусти приложение.</p>
 ${slider('volume','Громкость, %',0,100,s.volume)}${slider('pre','Предусиление, дБ',-12,12,s.pre)}${slider('bass','Бас, дБ',0,12,s.bass)}${slider('balance','Баланс',-100,100,s.balance)}
 <label><input type="checkbox" id="mono" ${s.mono?'checked':''}> Моно</label>
 Компрессия <select id="mode">${['Выкл','Тихий','Обычный','Громкий'].map((n,i)=>'<option '+(s.mode===i?'selected':'')+'>'+n+'</option>').join('')}</select>
 <h3>Эквалайзер</h3><select id="preset"><option disabled selected>Выбрать пресет</option>${[...Object.keys(curves),...s.custom.map(c=>c.name)].map(n=>'<option>'+esc(n)+'</option>').join('')}</select>
 <svg style="width:100%;height:auto" viewBox="0 0 300 110"><path d="M5 55H295" stroke="#fff4"/><polyline id="curve" fill="none" stroke="#42e686" stroke-width="3"/></svg>
 ${hz.map((f,i)=>slider(i,f+' Гц · дБ',-12,12,s.bands[i])).join('')}
 <button id="keep">Сохранить пресет</button><button id="drop">Удалить выбранный</button><button id="reset">Сбросить</button>`)
 const draw=()=>$('#curve').setAttribute('points',s.bands.map((v,i)=>(6+i*32)+','+(55-v*4)).join(' '))
 draw()
 function commit(){
 state.options.sound=s
 try{applySound()}catch{alert('Обработка недоступна в этом браузере');s.enabled=false;$('#enabled').checked=false}
 save();draw()
 }
 $('#discover').onchange=e=>{state.options.discover=e.target.checked;save();renderHome()}
 for(const k of ['enabled','mono'])$('#'+k).onchange=e=>{s[k]=e.target.checked;commit()}
 $('#mode').onchange=e=>{s.mode=e.target.selectedIndex;commit()}
 for(const el of $$('#studio input[type=range]')){
 el.oninput=()=>{
 const key=el.dataset.key
 if(isNaN(key))s[key]=+el.value
 else s.bands[key]=+el.value
 el.previousElementSibling.textContent=el.value
 state.options.sound=s;draw();applySound()
 }
 el.onchange=commit
 }
 const index=()=>$('#preset').selectedIndex-1-Object.keys(curves).length
 $('#preset').onchange=()=>{
 s.bands=[...(index()<0?curves[$('#preset').value]:s.custom[index()].bands)]
 s.bands.forEach((v,i)=>{const el=$('[data-key="'+i+'"]');el.value=v;el.previousElementSibling.textContent=v})
 commit()
 }
 $('#keep').onclick=()=>{
 const name=prompt('Имя пресета')?.trim()
 if(name){s.custom.push({name:name.slice(0,40),bands:[...s.bands]});commit();settings()}
 }
 $('#drop').onclick=()=>{if(index()>=0){s.custom.splice(index(),1);commit();settings()}else alert('Выбери свой пресет')}
 $('#reset').onclick=()=>{delete state.options.sound;applySound();save();settings()}
}
async function jobsPanel(){
 try{
 const jobs=await api('/api/jobs')
 panel('Импорт','<p>Для импорта из медиатеки пришли боту скриншоты или список «Артист — Трек». Для отмены загрузки дождись окончания текущей операции.</p><button onclick="jobsPanel()">Обновить</button>'+jobs.map((j,i)=>'<p>'+esc(j.detail)+'</p>'+(j.status==='done'?'':'<button data-job="'+i+'">'+(['error','cancelled'].includes(j.status)?'Повторить':'Отменить')+'</button>')).join(''))
 for(const el of $$('[data-job]'))el.onclick=async()=>{
 const j=jobs[el.dataset.job]
 try{await api(['/error','/cancelled'].includes('/'+j.status)?'/api/retry':'/api/cancel',{id:j.id});jobsPanel()}catch(e){alert(e.message)}
 }
 }catch(e){alert(e.message)}
}
async function restoreFile(file){
 if(!file||!confirm('Восстановить треки и настройки в пустую базу?')) return
 try{
 if(file.size>8388608)throw Error('Максимальный размер копии 8 МБ')
 await api('/api/restore',JSON.parse(await file.text()))
 location.reload()
 }catch(err){alert(err.message)}
}
