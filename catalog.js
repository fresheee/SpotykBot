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
 panel('Альбом',releaseHeader(r)+'<button class="primary" id="play-release">Слушать альбом</button>'+r.tracks.map((t,i)=>`<button class="cat-row" data-index="${i}"><span>${i+1}</span><span class="cat-info"><b>${esc(t.title)}</b><small>${esc(t.artists.join(', '))}</small></span>${t.duration?clock(t.duration):''}</button>`).join(''))
 const play=i=>{sheet.close();original=null;playbackQueue=r.tracks.slice();playTrack(playbackQueue[i],true)}
 $('#play-release').onclick=()=>play(0)
 for(const b of $$('#studio [data-index]'))b.onclick=()=>play(b.dataset.index)
}
$('#library-content').addEventListener('click',e=>{
 const button=e.target.closest('[data-localalbum]')
 if(button)localRelease(releases[button.dataset.localalbum])
})
