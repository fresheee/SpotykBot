'use strict'
const coverFor = url => `<span class="cat-art">${icon('music')}${url ? `<img loading="lazy" referrerpolicy="no-referrer" src="${esc(url)}" alt="" onerror="this.remove()">` : ''}</span>`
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
 panel('Альбом',releaseHeader(r)+'<button class="primary" id="play-release">Слушать альбом</button>'+r.tracks.map((t,i)=>`<div class="album-song"><button class="cat-row" data-index="${i}"><span>${i+1}</span><span class="cat-info"><b>${esc(t.title)}</b><small>${esc(t.artists.join(', '))}</small></span>${t.duration?clock(t.duration):''}</button>${savedButton(t)}</div>`).join(''))
 const play=i=>{sheet.close();original=null;playbackQueue=r.tracks.slice();playTrack(playbackQueue[i],true)}
 $('#play-release').onclick=()=>play(0)
 for(const b of $$('#studio [data-index]'))b.onclick=()=>play(b.dataset.index)
}
$('#library-content').addEventListener('click',e=>{
 const button=e.target.closest('[data-localalbum]')
 if(button)localRelease(releases[button.dataset.localalbum])
})

const savedButton=t=>`<button class="saved-track" data-action="remove" data-id="${esc(t.id)}" aria-label="Убрать из медиатеки — ${esc(t.title)}" title="Убрать из медиатеки"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="m7 12 3 3 7-7"/></svg></button>`
async function removeSaved(id){
 const t=byTrack(id)
 if(!authenticated||!t||!confirm('Убрать «'+t.title+'» из медиатеки? Файл останется в Telegram.'))return
 try{
  await api('/api/remove',{id})
  sheet.close()
  if(activeTrack?.id===id){
   now.close()
   $('#close-player').click()
  }
  playbackQueue=playbackQueue.filter(x=>x.id!==id)
  if(original)original=original.filter(x=>x.id!==id)
  if(activeTrack)refreshPlayer()
  state.tracks=state.tracks.filter(x=>x.id!==id)
  const without=ids=>ids.filter(x=>x!==id)
  state.likes=without(state.likes)
  for(const key of ['history','dislikes'])if(state.options[key])state.options[key]=without(state.options[key])
  for(const list of state.options.lists||[])list.ids=without(list.ids)
  save()
  render()
  await sync()
 }catch(err){alert(err.message)}
}

const scForm=$('#sc-form'), scResults=$('#sc-results'), scRights=$('#sc-rights input')
let matches=[], sending=false, scRequest=0
function showMatches(){
 if(!matches.length)return
 const existing=new Map(tracks().filter(t=>t.sourcePage).map(t=>[t.sourcePage,t]))
 scResults.innerHTML=matches.map((x,i)=>{
  const t=existing.get(x.page)
  const add=`<button class="sc-add" data-choice="${i}" aria-label="Добавить ${esc(x.title)}" ${sending?'disabled':''}>${icon('plus')}</button>`
  return `<div class="sc-hit">${coverFor(x.art)}<a target="_blank" rel="noopener noreferrer" href="${esc(x.page)}"><b>${esc(x.title)}</b><small>${esc(x.artist)} · ${clock(x.seconds)}</small>${x.reason?`<small>${esc(x.reason)}</small>`:''}</a>${t?savedButton(t):x.reason?'':add}</div>`
 }).join('')
 $('#sc-rights').hidden=!matches.some(x=>!x.reason&&!existing.has(x.page))
}
scForm.onsubmit=async e=>{
 e.preventDefault()
 if(sending)return
 const request=++scRequest
 const status=$('#sc-status')
 status.textContent='Ищу в SoundCloud…'
 matches=[]
 scResults.replaceChildren()
 $('#sc-rights').hidden=true
 $('#sc-progress').textContent=''
 scRights.checked=false
 try{
  const result=await api('/api/sc/search',{query:$('#sc-query').value.trim()})
  if(request!==scRequest)return
  matches=result.tracks
  status.textContent=matches.length?(matches[0].album||'SoundCloud')+' · '+matches.length:'Ничего не найдено. Попробуй другое название.'
  showMatches()
 }catch(err){if(request===scRequest)status.textContent=err.message}
}
scResults.onclick=async e=>{
 const button=e.target.closest('[data-choice]')
 if(!button||sending)return
 const x=matches[Number(button.dataset.choice)]
 const message=$('#sc-progress')
 if(!scRights.checked){
  scRights.focus()
  message.textContent='Сначала подтверди разрешение на скачивание.'
  return
 }
 sending=true
 scForm.querySelector('button').disabled=true
 message.textContent='Загружаю «'+x.title+'» в Telegram…'
 showMatches()
 try{
  await api('/api/sc/add',{key:x.key,authorized:true})
  message.textContent='«'+x.title+'» в медиатеке.'
  await sync()
 }catch(err){message.textContent=err.message}
 finally{sending=false;scForm.querySelector('button').disabled=false;showMatches()}
}
