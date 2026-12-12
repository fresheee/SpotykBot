'use strict'
const coverFor = url => `<span class="cat-art">${icon('music')}${url ? `<img loading="lazy" referrerpolicy="no-referrer" src="${esc(url)}" alt="" onerror="this.remove()">` : ''}</span>`
const tile=(r,i,action)=>`<button class="release-tile" data-${action}="${i}">${coverFor(r.art)}<b>${esc(r.title)}</b><small>${esc(r.artist)} · ${esc(r.source)}</small><small>${trackCount(r.count)}</small></button>`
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
 for(const saved of state.options.albums||[]){
  const songs=resolveIds(saved.ids)
  if(!songs.length)continue
  groups.set(saved.page,{title:saved.name,artist:saved.artist,source:'Альбом',art:saved.art||songs[0].artwork,
   tracks:songs.map((t,i)=>({...t,album:saved.name,position:i+1})),count:songs.length})
 }
 const albums=[...groups.values()]
 for(const r of albums)r.tracks.sort((a,b)=>(a.position||9999)-(b.position||9999))
 return albums
}
function libraryAlbums(){
 releases=groupedAlbums()
 return releases.length?section('Альбомы','<div class="release-grid">'+releases.map((r,i)=>tile(r,i,'localalbum')).join('')+'</div>'):''
}
function albumTrash(r){
 const button=document.createElement('button')
 button.className='album-trash'
 button.setAttribute('aria-label','Удалить альбом из медиатеки')
 button.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7"/></svg>'
 button.onclick=()=>removeSaved(r.tracks.map(t=>t.id))
 return button
}
function localRelease(r){
 panel(r.source,releaseHeader(r)+'<button class="primary" id="play-release" '+(r.count?'':'disabled')+'>Слушать</button>'+r.tracks.map((t,i)=>`<div class="album-song"><button class="cat-row" data-index="${i}"><span>${i+1}</span><span class="cat-info"><b>${esc(t.title)}</b><small>${esc(t.artists.join(', '))}</small></span>${t.duration?clock(t.duration):''}</button>${savedButton(t)}</div>`).join(''))
 if(r.source==='Альбом')$('#play-release').after(albumTrash(r))
 const play=i=>{sheet.close();original=null;playbackQueue=r.tracks.slice();playTrack(playbackQueue[i],true)}
 $('#play-release').onclick=()=>play(0)
 for(const b of $$('#studio [data-index]'))b.onclick=()=>play(b.dataset.index)
}
$('#library-content').addEventListener('click',e=>{
 const button=e.target.closest('[data-localalbum]')
 if(button)localRelease(releases[button.dataset.localalbum])
})

const savedButton=t=>`<button class="saved-track" data-action="remove" data-id="${esc(t.id)}" aria-label="Убрать из медиатеки — ${esc(t.title)}" title="Убрать из медиатеки"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="m7 12 3 3 7-7"/></svg></button>`
async function removeSaved(target){
 const album=Array.isArray(target)
 const ids=album?target:[target]
 if(!authenticated||!ids.length||!ids.every(id=>byTrack(id)))return
 const removed=new Set(ids)
 try{
  const receipt=await api('/api/remove',{ids})
  const positions=new Map(memberships().map(([key,list])=>[key,list.slice()]))
  sheet.close()
  if(removed.has(activeTrack?.id)){
   now.close()
   $('#close-player').click()
  }
  const keep=t=>!removed.has(t.id)
  playbackQueue=playbackQueue.filter(keep)
  if(original)original=original.filter(keep)
  if(activeTrack)refreshPlayer()
  state.tracks=state.tracks.filter(keep)
  for(const [,list] of memberships()){
   for(let i=list.length-1;i>=0;i--)if(removed.has(list[i]))list.splice(i,1)
  }
  offerUndo(ids,receipt,positions,album)
  save()
  render()
  await sync()
 }catch(err){alert(err.message)}
}

function memberships(){
 const result=[['likes',state.likes],['history',state.options.history||[]]]
 for(const k of ['lists','albums']){
  for(const [i,l] of (state.options[k]||[]).entries())result.push([k+':'+(l.page||i+':'+l.name),l.ids])
 }
 return result
}
function offerUndo(ids,receipt,positions,album){
 document.getElementById('undo-track')?.remove()
 const bar=document.createElement('div')
 bar.id='undo-track'
 bar.setAttribute('role','status')
 bar.innerHTML='<span>'+(album?'Альбом удалён':'Трек удалён')+'</span><button>Отменить</button>'
 document.body.append(bar)
 const expiry=setTimeout(()=>bar.remove(),7000)
 bar.querySelector('button').onclick=async e=>{
  clearTimeout(expiry)
  e.currentTarget.disabled=true
  try{
   await api('/api/undo',{ids,...receipt})
   const restored=new Set(ids)
   for(const [key,list] of memberships()){
    positions.get(key)?.forEach((id,i)=>{
     if(restored.has(id)&&!list.includes(id))list.splice(i,0,id)
    })
   }
   save()
   await sync()
   bar.remove()
  }catch(err){bar.textContent=err.message;setTimeout(()=>bar.remove(),3500)}
 }
}

const categories={albums:'Альбомы',tracks:'Треки',playlists:'Плейлисты'}
function tabs(root,select){
 for(const [key,label] of Object.entries(categories)){
  const b=document.createElement('button')
  b.textContent=label
  b.dataset.kind=key
  b.onclick=()=>{highlight(root,key);select(key)}
  root.append(b)
 }
 highlight(root,'tracks')
}
function highlight(root,key){
 for(const b of root.children)b.setAttribute('aria-pressed',String(b.dataset.kind===key))
}
function trackCount(n){
 const end=n%10
 return n+' '+(n%100>=11&&n%100<=14?'треков':end===1?'трек':end>=2&&end<=4?'трека':'треков')
}
let localKind='tracks',localItems=[]
tabs($('#local-tabs'),key=>{localKind=key;renderSearch()})
function renderSearch(){
 const q=norm($('#search-input').value)
 const root=$('#search-results')
 let html=''
 if(localKind==='tracks')html=searchMatches().map(t=>row(t)).join('')
 else{
  const lists=(state.options.lists||[]).map(l=>{
   const songs=resolveIds(l.ids)
   return {title:l.name,artist:'',source:'Плейлист',art:songs[0]?.artwork,tracks:songs,count:songs.length}
  })
  localItems=(localKind==='albums'?groupedAlbums():lists).filter(x=>norm(x.title+' '+x.artist).includes(q))
  if(localItems.length)html='<div class="release-grid">'+localItems.map((x,i)=>tile(x,i,'found')).join('')+'</div>'
 }
 root.innerHTML=(q?'<button class="secondary-btn remote-search">Искать в SoundCloud</button>':'')+section('В медиатеке',html||'<p class="empty">Ничего не найдено.</p>')
}
$('#search-results').onclick=e=>{
 const b=e.target.closest('button')
 if(!b)return
 if(b.dataset.found!==undefined)localRelease(localItems[b.dataset.found])
 if(b.matches('.remote-search')&&!sending){
  showPage('create')
  $('#sc-query').value=$('#search-input').value
  scKind=localKind
  highlight($('#sc-tabs'),scKind)
  scForm.requestSubmit()
 }
}

const scForm=$('#sc-form'), scResults=$('#sc-results'), scQuery=$('#sc-query')
const progressText=$('#sc-progress'), scStatus=$('#sc-status')
let matches=[], sets=[], collection=null, sending=false, scRequest=0, scKind='tracks', previousSearch=null
tabs($('#sc-tabs'),key=>{
 scKind=key
 if(scQuery.value.trim().length>=2)searchCloud(scQuery.value.trim())
})
function showMatches(){
 if(sets.length){
  scResults.innerHTML=sets.map((x,i)=>`<button class="sc-hit sc-set" data-set="${i}">${coverFor(x.art)}<span><b>${esc(x.title)}</b><small>${esc(x.artist)}</small><small>${trackCount(x.count)}</small></span>›</button>`).join('')
  return
 }
 const existing=new Map(tracks().filter(t=>t.sourcePage).map(t=>[t.sourcePage,t]))
 const disabled=sending?'disabled':''
 const header=collection?`<div class="sc-collection">
 ${previousSearch?'<button data-return '+disabled+'>‹ К результатам</button>':''}
 <b>${esc(collection.title)}</b><small>${esc(collection.artist)} · ${trackCount(collection.count)}</small>
 ${matches.some(x=>!x.reason)?`<button class="add-button" data-batch ${disabled}>${collection.kind==='albums'?'Загрузить альбом':'Загрузить плейлист'}</button>`:''}</div>`:''
 scResults.innerHTML=header+matches.map((x,i)=>{
  const t=existing.get(x.page)
  const add=`<button class="sc-add" data-choice="${i}" aria-label="Добавить ${esc(x.title)}" ${disabled}>${icon('plus')}</button>`
  return `<div class="sc-hit">${coverFor(x.art)}<a target="_blank" rel="noopener noreferrer" href="${esc(x.page)}"><b>${x.number?x.number+'. ':''}${esc(x.title)}</b><small>${esc(x.artist)} · ${clock(x.seconds)}</small>${x.reason?`<small>${esc(x.reason)}</small>`:''}</a>${t?savedButton(t):x.reason?'':add}</div>`
 }).join('')
}
scForm.onsubmit=e=>{e.preventDefault();searchCloud(scQuery.value.trim())}
async function searchCloud(query,back=null){
 if(sending)return
 const request=++scRequest
 scStatus.textContent='Ищу в SoundCloud…'
 matches=[];sets=[];collection=null;previousSearch=back
 scResults.replaceChildren()
 progressText.textContent=''
 try{
  const result=await api('/api/sc/search',{query,kind:scKind})
  if(request!==scRequest)return
  matches=result.tracks||[]
  sets=result.sets||[]
  collection=result.collection||null
  if(collection||matches.length){
   scKind=collection?.kind||'tracks'
   highlight($('#sc-tabs'),scKind)
  }
  scStatus.textContent=collection?('Доступно в списке '+matches.length+' из '+collection.count):
   matches.length||sets.length?'SoundCloud · '+(matches.length||sets.length):'Ничего не найдено. Попробуй другое название.'
  showMatches()
 }catch(err){if(request===scRequest)scStatus.textContent=err.message}
}
function includeSong(info,x,id){
 const albums=info.kind==='albums'
 const list=albums?(state.options.albums??=[]):(state.options.lists??=[])
 let group=list.find(l=>l.page===info.page)
 if(!group){
  group={page:info.page,name:info.title,artist:info.artist,art:info.art,ids:[]}
  list.push(group)
 }
 if(!group.ids.includes(id))group.ids.push(id)
 const order=new Map(matches.map(t=>[t.page,t.number]))
 const position=tid=>tid===id?x.number:order.get(byTrack(tid)?.sourcePage)??Infinity
 group.ids.sort((a,b)=>position(a)-position(b))
 save()
}
scResults.onclick=async e=>{
 const button=e.target.closest('button')
 if(!button||sending)return
 if(button.hasAttribute('data-return'))return searchCloud(previousSearch)
 if(button.dataset.set!==undefined)return searchCloud(sets[button.dataset.set].page,scQuery.value.trim())
 const batch=button.hasAttribute('data-batch')
 if(!batch&&button.dataset.choice===undefined)return
 const queue=batch?matches:[matches[Number(button.dataset.choice)]]
 sending=true
 for(const el of $$('#sc-form button,#sc-tabs button,#sc-query'))el.disabled=true
 showMatches()
 let added=0,failure=''
 try{
  for(const [i,x] of queue.entries()){
   if(x.reason){failure=x.reason;continue}
   progressText.textContent=`Загрузка ${i+1} из ${queue.length} · ${x.title}`
   try{
    const known=tracks().find(t=>t.sourcePage===x.page)
    const {id}=known||await api('/api/sc/add',{key:x.key})
    if(collection)includeSong(collection,x,id)
    added++
    if(!known)await sync()
   }catch(err){failure=err.message}
  }
  if(collection)render()
  const total=batch?collection.count:1
  progressText.textContent=batch?`В медиатеке ${added} из ${total}. ${failure}`:
   added?'«'+queue[0].title+'» в медиатеке.':failure
 }finally{
  sending=false
  for(const el of $$('#sc-form button,#sc-tabs button,#sc-query'))el.disabled=false
  showMatches()
 }
}
