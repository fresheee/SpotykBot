const sheet=$('#studio'), audio=$('#local-audio')
let repeat=0, original, screenName
function panel(title,body){
 screenName=title
 sheet.innerHTML='<button style="float:right" onclick="sheet.close()">Закрыть</button><h2>'+esc(title)+'</h2>'+body
 themes.open(sheet)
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
function showHistory(){
 const list=resolveIds(state.options.history||[])
 panel('История прослушивания',list.map(t=>row(t)).join(''))
 for(const b of $$('#studio .track-open'))b.onclick=()=>sheet.close()
}
function collections(){
 const lists=state.options.lists||[]
 return section('Плейлисты',lists.map((l,i)=>`<div class="list-block">
  <div class="album-song"><b>${esc(l.name)}</b><button onclick="playlist(${i})">Изменить</button>
  <button class="secondary-btn" ${l.ids.length?'':'disabled'} onclick="startList(${i})">Слушать</button></div>
  ${resolveIds(l.ids).map(t=>row(t)).join('')}</div>`).join(''),
  '<button class="secondary-btn" id="new-playlist" onclick="playlist()">＋ Создать</button>')
}
function startList(i){
 playbackQueue=resolveIds(state.options.lists[i].ids)
 original=null
 playTrack(playbackQueue[0],true)
}
function playlist(i,addId){
 const lists=state.options.lists||=[]
 const l=lists[i]||{ids:[],name:''}
 panel('Плейлист','<input id="listname" required placeholder="Название" maxlength="80" value="'+esc(l.name)+'">'+[...new Set([...resolveIds(l.ids),...state.tracks])].map(t=>'<label><input type="checkbox" value="'+esc(t.id)+'" '+(l.ids.includes(t.id)||addId===t.id?'checked':'')+'> '+esc(t.title+' · '+t.artists)+'</label>').join('')+'<button class="primary" id="commit">Сохранить</button>')
 if(lists[i]){
  const drop=document.createElement('button')
  drop.textContent='Удалить плейлист'
  drop.onclick=()=>{
   if(!confirm('Удалить плейлист? Треки останутся в медиатеке.'))return
   state.options.lists=state.options.lists.filter((_,index)=>index!==i)
   save();sheet.close();showPage('library')
  }
  sheet.append(drop)
 }
 $('#commit').onclick=()=>{
 const name=$('#listname').value.trim()
 if(!name)return $("#listname").focus()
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
 themes.open(now)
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
 '<div class="album-song"><b>'+esc(activeTrack.title)+'</b>'+savedButton(activeTrack)+'</div>'+
 '<button id="mix">Перемешать · '+(original?'вкл':'выкл')+'</button>'+
 '<button id="loop">Повтор · '+['выкл','всё','трек'][repeat]+'</button>'+
 '<button id="add-to-list">В плейлист</button>'+
 '<button id="stop">Остановить</button><h3>Очередь</h3>'+
 playbackQueue.map((x,i)=>'<button class="q" data-index="'+i+'">'+(activeTrack.id===x.id?'▶ ':'')+esc(x.title+' · '+x.artists.join(', '))+'</button>').join(''))
 for(const b of $$('#studio .q'))b.onclick=()=>{sheet.close();playTrack(playbackQueue[b.dataset.index],true)}
 $('#add-to-list').onclick=()=>{
  const id=activeTrack.id
  const lists=state.options.lists||[]
  now.close()
  panel('В плейлист','<button id="from-track">＋ Создать плейлист</button>'+lists.map((l,i)=>
   `<button class="q" data-list="${i}">${esc(l.name)}${l.ids.includes(id)?' ✓':''}</button>`).join(''))
  $('#from-track').onclick=()=>playlist(undefined,id)
  for(const b of $$('#studio [data-list]'))b.onclick=()=>playlist(Number(b.dataset.list),id)
 }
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
function settings(){
 const owner=profile==='owner'
 panel('Настройки',`${themes.picker()}
 <h3>Медиатека</h3>
 ${owner?'<button id="manage-codes">Личные коды</button>':'<button id="pair">Привязать Telegram</button><div id="pair-command"></div>' }
 <button id="logout">Выйти</button>
 ${owner?`<p><a href="/api/backup" download>Скачать копию моей медиатеки</a></p>
 <label>Восстановить в пустую базу<input type="file" accept=".json" onchange="restoreFile(this.files[0])"></label>`:''}
 <p>Spotyk 0.14.0 · Тема сохраняется на этом устройстве.</p>`)
 if(owner)$('#manage-codes').onclick=manageCodes
 else $('#pair').onclick=async()=>{
  const target=$('#pair-command')
  try{
   const data=await api('/api/pair',{})
   target.innerHTML=`<p>Отправь эту команду боту в личном чате в течение 5 минут. Затем можно отправлять ему аудиофайлы. Для отключения используй /unlink.</p><input readonly value="${esc(data.command)}" onclick="this.select()">`
  }catch(err){target.textContent=err.message}
 }
 $('#logout').onclick=async()=>{
  try{
   await write
   await api('/api/logout',{})
   location.replace('/?login=1')
  }catch(err){alert(err.message)}
 }
}
async function manageCodes(){
 panel('Личные коды',`<p>Для каждого человека создай отдельный код. Один код открывает одну и ту же библиотеку на всех устройствах.</p>
 <form id="issue-code"><input id="guest-name" placeholder="Имя" maxlength="48" required><button class="primary">Создать код</button></form>
 <div id="issued" role="status"></div><div id="profiles"></div>`)
 const issued=$('#issued'), profiles=$('#profiles')
 async function refresh(){
  const rows=await api('/api/profiles')
  profiles.innerHTML=rows.map(r=>`<div class="album-song"><b>${esc(r.name)}</b><button data-revoke="${esc(r.id)}">Отозвать</button></div>`).join('')
 }
 profiles.onclick=async e=>{
  const id=e.target.dataset.revoke
  if(!id||!confirm('Закрыть доступ по коду на всех устройствах? Повторно войти по нему будет нельзя.'))return
  try{await api('/api/revoke',{id});issued.replaceChildren();await refresh()}catch(err){alert(err.message)}
 }
 $('#issue-code').onsubmit=async e=>{
  e.preventDefault()
  const form=e.target, button=form.querySelector('button')
  button.disabled=true
  try{
   const {code}=await api('/api/profiles',{name:form.querySelector('input').value})
   issued.innerHTML=`<p>Сохрани этот код. Он показывается один раз и действует до отзыва.</p><input readonly aria-label="Личный код" value="${esc(code)}"><button>Скопировать</button>`
   issued.querySelector('button').onclick=async ev=>{
    const b=ev.currentTarget
    try{await navigator.clipboard.writeText(code);b.textContent='Скопировано'}catch{issued.querySelector('input').select()}
   }
   form.reset()
   await refresh()
  }catch(err){alert(err.message)}finally{button.disabled=false}
 }
 try{await refresh()}catch(err){profiles.textContent=err.message}
}
async function restoreFile(file){
 if(!file||!confirm('Восстановить треки и настройки в пустую базу?')) return
 try{
 if(file.size>8388608)throw Error('Максимальный размер копии 8 МБ')
 await api('/api/restore',JSON.parse(await file.text()))
 location.reload()
 }catch(err){alert(err.message)}
}
