'use strict'
const coverFor = url => `<span class="cat-art">${icon('music')}${url ? `<img loading="lazy" referrerpolicy="no-referrer" src="${esc(url)}" alt="" onerror="this.remove()">` : ''}</span>`
const sourceLink=(url,label)=>`<a target="_blank" rel="noopener noreferrer" href="${esc(url)}">${esc(label)}</a>`
const musicName=t=>t.artist+' — '+t.title
const tile=(r,i,action)=>`<button class="release-tile" data-${action}="${i}">${coverFor(r.art)}<b>${esc(r.title)}</b><small>${esc(r.artist)} · ${esc(r.source)}${r.count?' · '+Number(r.count):''}</small></button>`
const releaseHeader=r=>`<div class="release-head">${coverFor(r.art)}<h2>${esc(r.title)}</h2><p>${esc(r.artist)} · ${esc(r.source)}</p></div>`
let releases=[]
function groupedAlbums(){
 const groups=new Map()
 for(const t of tracks()){
  if(!t.album)continue
  const key=t.release||JSON.stringify([norm(t.artists[0]),norm(t.album)])
  if(!groups.has(key))groups.set(key,{title:t.album,artist:t.artists.join(', '),art:'',source:'Альбом',tracks:[]})
  const r=groups.get(key)
  r.tracks.push(t)
  r.art ||= t.artwork
  r.count=r.tracks.length
 }
 const albums=[...groups.values()]
 for(const r of albums)r.tracks.sort((a,b)=>(a.position||9999)-(b.position||9999))
 return albums
}
function libraryAlbums(){
 releases=groupedAlbums()
 return releases.length?section('Альбомы','<div class="release-grid">'+releases.map((r,i)=>tile(r,i,'localalbum')).join('')+'</div>'):''
}
function localRelease(r){
 panel('Альбом',releaseHeader(r)+'<button class="primary" id="play-release">Слушать альбом</button>'+r.tracks.map((t,i)=>`<button class="cat-row" data-index="${i}"><span>${i+1}</span><span class="cat-info"><b>${esc(t.title)}</b><small>${esc(t.artists.join(', '))}</small></span>${t.duration?clock(t.duration):''}</button>`).join(''))
 const play=i=>{sheet.close();original=null;playbackQueue=r.tracks.slice();playTrack(playbackQueue[i],true)}
 $('#play-release').onclick=()=>play(0)
 for(const b of $$('#studio [data-index]'))b.onclick=()=>play(b.dataset.index)
}
$('#library-content').addEventListener('click',e=>{
 const button=e.target.closest('[data-localalbum]')
 if(button)localRelease(releases[button.dataset.localalbum])
})
const results=$('#catalog-results'),statusText=$('#catalog-status')
let found,term,filterName,shown,albumRequest=0
function resultRow(t,i,inside=false){
 const label=inside?t.title:musicName(t)
 const action=t.download?`<button class="get" data-grab="${i}">Скачать</button>`:inside?`<button class="get external" data-find="${i}">Найти</button>`:sourceLink(t.page,'Открыть').replace('<a ','<a class="get external" ')
 return `<div class="cat-row">${inside?'<span>'+(i+1)+'</span>':coverFor(t.art)}<span class="cat-info"><b>${esc(label)}</b><small>${sourceLink(t.page,'('+t.source+')')}${t.duration?' · '+clock(t.duration):''}${inside?' · '+esc(t.artist):''}</small></span>${action}</div>`
}
function renderResults(){
 const choices=[['tracks','Треки'],['albums','Альбомы'],['free','Скачать']]
 const rows=filterName==='free'?found.tracks.filter(t=>t.download):found[filterName]
 const list=filterName==='albums'?'<div class="release-grid">'+rows.slice(0,shown).map((r,i)=>tile(r,i,'release')).join('')+'</div>':rows.slice(0,shown).map((t,i)=>resultRow(t,i)).join('')
 const q=encodeURIComponent(term)
 const external=[['YouTube','https://www.youtube.com/results?search_query='],['VK','https://vk.com/search?c%5Bsection%5D=audio&c%5Bq%5D='],['Зайцев.нет','https://zaycev.net/search.html?query_search='],['Mail.ru','https://go.mail.ru/search?q='],['SoundCloud','https://soundcloud.com/search/sounds?q='],['Bandcamp','https://bandcamp.com/search?q=']]
 results.innerHTML='<div class="cat-tabs">'+choices.map(([id,n])=>`<button data-cat="${id}" aria-pressed="${filterName===id}">${n}</button>`).join('')+'</div>'+
 (list&&rows.length?list:'<p>По этому запросу нет '+(filterName==='free'?'файлов для загрузки.':'результатов в разделе.')+'</p>')+
 (rows.length>shown?'<button class="more">Показать ещё</button>':'')+
 '<h3>Искать на других сайтах</h3><div class="src-links">'+external.map(([n,url])=>sourceLink(url+q,n)).join('')+'</div>'+
 (found.failed.length?'<p class="unavailable">Не ответили: '+esc(found.failed.join(', '))+'</p>':'')
 results.onclick=e=>{
  const b=e.target.closest('button')
  if(!b)return
  const d=b.dataset
  if(d.cat){filterName=d.cat;shown=7;renderResults()}
  else if(b.classList.contains('more')){shown+=7;renderResults()}
  else if(d.release!==undefined)openRelease(rows[d.release])
  else if(d.grab!==undefined)askImport(rows[d.grab])
 }
}
$('#catalog-form').onsubmit=async e=>{
 e.preventDefault()
 const button=e.currentTarget.querySelector('button')
 if(button.disabled)return
 term=$('#query').value.trim()
 if(/^https:\/\//i.test(term)){
  $('#yt-import').open=true
  $('#yt-input').value=term
  $('#yt-import').scrollIntoView({block:'start'})
  return youtubeSearch(term)
 }
 button.disabled=true;button.textContent='Ищу…';results.replaceChildren()
 statusText.textContent='Проверяю каталоги и доступность файлов…'
 try{
  found=await api('/api/catalog',{query:term})
  shown=7;filterName=found.tracks.length?'tracks':'albums'
  statusText.textContent='Для «'+term+'» · Треки: '+found.tracks.length+' · Альбомы и релизы: '+found.albums.length
  renderResults()
 }catch(err){statusText.textContent=err.message}
 finally{button.disabled=false;button.textContent='Поиск'}
}
async function openRelease(r){
 const request=++albumRequest
 panel('Релиз',releaseHeader(r)+'<p>Загружаю список треков…</p>')
 try{
  const a=await api('/api/album',{key:r.key})
  if(!sheet.open||request!==albumRequest||screenName!=='Релиз')return
  panel('Альбом',releaseHeader(r)+(a.download?`<button class="primary" id="all-songs">Скачать альбом · ${a.count}</button>`:'<p>Для альбома нет общей загрузки. Выбери трек ниже.</p>')+
   a.tracks.map((t,i)=>resultRow(t,i,true)).join('')+(a.count>a.tracks.length?'<p>Показаны первые 200 треков.</p>':''))
  if(a.download)$('#all-songs').onclick=()=>askImport({...r,key:a.key},a.count)
  for(const b of $$('#studio [data-grab]'))b.onclick=()=>askImport(a.tracks[b.dataset.grab])
  for(const b of $$('#studio [data-find]'))b.onclick=()=>{
   sheet.close();$('#query').value=musicName(a.tracks[b.dataset.find]);$('#catalog-form').requestSubmit()
  }
 }catch(err){if(sheet.open&&request===albumRequest&&screenName==='Релиз')panel('Релиз',releaseHeader(r)+'<p>'+esc(err.message)+'</p>'+sourceLink(r.page,'Открыть источник ↗'))}
}
function askImport(item,count){
 panel('В медиатеку',releaseHeader(item)+sourceLink(item.page,'Открыть источник ↗')+
 (item.source==='YouTube'?'<p>Только для записей, которые разрешено скачивать. Формат MP3, до 20 МБ на трек.</p>':'')+
 (item.license?'<p>'+esc(item.license)+'</p>':'')+
 '<form id="accept"><label><input type="checkbox" required> У меня есть разрешение на скачивание</label><label><input type="checkbox" id="also-follow"> Добавить в любимые артисты</label><button class="primary">Скачать '+(count?(item.source==='YouTube'?'плейлист · ':'альбом · ')+count:'трек')+'</button><p role="status"></p></form>')
 $('#accept').onsubmit=async e=>{
  e.preventDefault()
  const form=e.currentTarget,button=form.querySelector('button')
  button.disabled=true
  try{
   const job=await api('/api/acquire',{key:item.key,authorized:true,follow:$('#also-follow').checked})
   if(form.isConnected)sheet.close()
   watchTransfer(job.id)
  }catch(err){form.querySelector('p').textContent=err.message;button.disabled=false}
 }
}
let watching=''
async function watchTransfer(id){
 watching=id
 const output=$('#transfer')
 output.textContent='В очереди импорта';output.scrollIntoView({block:'center'})
 try{
  while(watching===id){
   const job=await api('/api/jobs/'+id)
   if(watching!==id)return
   output.textContent=job.detail
   if(['error','done','cancelled'].includes(job.status)){await sync();return}
   await new Promise(resolve=>setTimeout(resolve,2500))
  }
 }catch{output.textContent='Проверь результат в очереди импорта.'}
}

async function youtubeSearch(query){
 const button=$('#yt-form button'),list=$('#yt-results'),label=$('#yt-status')
 if(button.disabled)return
 button.disabled=true
 label.textContent='Проверяю YouTube…'
 list.replaceChildren()
 try{
  const {tracks,album}=await api('/api/youtube',{query})
  label.textContent=album?album.title+' · '+tracks.length+' видео':'Выбери запись. Скачивание зависит от доступности видео.'
  list.innerHTML=(album?'<button class="add-button" id="yt-all">Добавить весь плейлист</button>':'')+tracks.map((t,i)=>resultRow(t,i)).join('')
  if(album)$('#yt-all').onclick=()=>askImport(album,tracks.length)
  for(const b of list.querySelectorAll('[data-grab]'))b.onclick=()=>askImport(tracks[b.dataset.grab])
 }catch(err){label.textContent=err.message}
 finally{button.disabled=false}
}
$('#yt-form').onsubmit=e=>{
 e.preventDefault()
 youtubeSearch($('#yt-input').value.trim())
}
