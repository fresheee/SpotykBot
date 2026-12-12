'use strict'
const themes = (() => {
 const labels = {green:'Зелёная', ipod:'2000s', arcade:'webb3.0'}
 const selected = () => Object.hasOwn(labels,state.options.theme) ? state.options.theme : 'green'
 const picker = () => `<h3>Тема</h3><div class="theme-picker">${Object.entries(labels).map(([id,name]) =>
  `<button data-theme-id="${id}" aria-pressed="${selected()===id}"><i></i>${name}</button>`).join('')}</div>`
 sheet.addEventListener('click', e => {
  const id = e.target.closest('[data-theme-id]')?.dataset.themeId
  if(!id)return
  state.options.theme=id
  save()
  sheet.close()
  now.close()
  showPage('home')
 })

 const device = document.createElement('section')
 device.id='device'
 $('.app').prepend(device)
 symbols.gear='<circle cx="12" cy="12" r="3.5"/><path d="M10 2h4l.6 2.5 2 .9 2.3-1.3 2.8 3-1.4 2.2.7 2 2 .7v3l-2.6.5-1 1.8.8 2.2-3.3 2-1.8-1.8-2.2.4L12 22H9l-.7-2.5-2-.9-2.1.7L2 16l1.7-1.8-.2-2L1 11V8l2.8-.4 1.4-1.9-.5-2L8 2.5l1.2 1.6Z"/>'
 symbols.bars='<path d="M3 5h18M3 12h18M3 19h18"/>'
 const btn=(key,name,img)=>`<button data-do="${key}" aria-label="${name}" title="${name}">${symbols[img]?glyph(img):icon(img)}</button>`
 const wheel=`<div class="lcd"><div class="status"><b></b><span></span><i></i></div><div class="display"></div><div class="pod-pages"></div><div class="transport"></div></div>
 <div class="wheel">${btn('menu','Меню','bars')}${btn('back','Назад','back')}${btn('settings','Настройки','gear')}${btn('create','Добавить','plus')}<button data-do="ok" aria-label="Выбрать"></button></div>`
 const links={library:'Медиатека',search:'Поиск',create:'Добавить',liked:'Любимые',feed:'Подборки',artists:'Артисты',settings:'Настройки'}
 const arcade=`<div class="badge"><i></i></div><header>SPOTYK<small>WEBB3.0 &nbsp; / &nbsp; MUSIC SYSTEM</small></header>
 <div class="arc-links">${Object.entries(links).map(([id,name],i)=>`<button data-do="${id}" style="--i:${i}"><small>0${i+1}</small>${name}</button>`).join('')}</div>
 <footer><div class="transport"></div><div class="arc-load"></div><div class="arc-info">PLAYER 01 <span>● SYSTEM READY</span></div></footer>`
 let mode='albums', index=0, albumIndex=0, items=[], beforeMenu
 function transport(){
  const target=device.querySelector('.lcd > .transport,footer .transport')
  if(!target)return
  const playing=activeTrack&&!audio.paused
  const status=device.querySelector('.status span')
  if(status)status.innerHTML=activeTrack?glyph(playing?'play':'pause'):''
  target.innerHTML=activeTrack?
   btn('prev','Предыдущий','prev')+btn('toggle',playing?'Пауза':'Играть',playing?'pause':'play')+btn('next','Следующий','forward')+
   `<button data-do="full">${esc(activeTrack.title)}</button>`:
   '<button data-do="library">Медиатека · '+tracks().length+'</button><button data-do="search">Поиск</button>'
 }
 const menu=()=>({albums:'Альбомы',songs:'Все треки',...(activeTrack?{full:'Сейчас играет'}:{}),...links})
 // Keep one set of forms, event handlers and playback controls in every theme.
 const pagesInPod=[...$$('.view'), now, sheet].map(node=>{
  const anchor=document.createComment(node.id)
  node.before(anchor)
  return {node,anchor}
 })
 const titles={search:'Поиск',library:'Медиатека',liked:'Любимые треки',artists:'Артисты',artist:'Исполнитель',feed:'Подборки',create:'Добавить музыку'}
 let lastPage='home', trail=[]
 function layer(){
  return sheet.open?sheet:now.open?now:current==='home'?null:$('#'+(current==='feed'?'home':current)+'-view')
 }
 function syncScreen(){
  if(document.body.dataset.theme!=='ipod')return
  const front=layer()
  for(const {node} of pagesInPod)node.inert=node!==front
  const lcd=device.querySelector('.lcd')
  lcd.classList.toggle('inside',!!front)
  lcd.classList.toggle('overlay',now.open||sheet.open)
  if(front)lcd.querySelector('.status b').textContent=sheet.open?screenName:now.open?'Сейчас играет':titles[current]
  else display()
 }
 for(const dialog of [now,sheet]){
  new MutationObserver(syncScreen).observe(dialog,{attributes:true,attributeFilter:['open'],childList:true})
 }
 function dismiss(){
  sheet.close()
  now.close()
 }
 function point(n){
  const root=layer()
  if(root===now){
   if(Number.isFinite(audio.duration))audio.currentTime=Math.max(0,Math.min(audio.duration,audio.currentTime+n*5))
   return
  }
  const slider=root.querySelector('input.pod-adjust')
  if(slider){
   slider.stepUp(n)
   slider.dispatchEvent(new Event('input'))
   slider.dispatchEvent(new Event('change'))
   return
  }
  const options=[...root.querySelectorAll('button:not(:disabled),input:not(:disabled),summary,select,a[href]')]
   .filter(el=>el.getClientRects().length&&!el.matches('.track-action'))
  const prev=root.querySelector('.pod-focus')
  const i=options.indexOf(prev)
  prev?.classList.remove('pod-focus')
  if(!options.length){root.scrollBy(0,n*50);return}
  const choice=options[Math.max(0,Math.min(options.length-1,i<0?(n>0?0:options.length-1):i+n))]
  choice.classList.add('pod-focus')
  choice.scrollIntoView({block:'nearest',inline:'nearest'})
 }
 function innerCommand(key){
  if(key==='back'){
   const slider=layer().querySelector('.pod-adjust')
   if(slider){slider.classList.remove('pod-adjust');return}
   if(sheet.open)sheet.close()
   else if(now.open)now.close()
   else showPage(trail.at(-1)||'home')
  }else if(key==='menu'){
   dismiss()
   if(mode!=='menu'){beforeMenu={mode,index};mode='menu';index=0}
   showPage('home')
  }else if(key==='create'){
   dismiss()
   showPage('create')
  }else if(key==='ok'){
   if(layer()===now)return $('#toggle').click()
   const target=layer().querySelector('.pod-focus')
   if(!target)return point(1)
   if(target.type==='range'){
    target.classList.toggle('pod-adjust')
    return
   }
   if(target.matches('input,select'))target.focus()
   target.click()
  }else return false
  return true
 }
 function display(){

  const albums=groupedAlbums()
  if(mode==='album'&&!albums[albumIndex])mode='albums'
  if(mode==='albums'&&!albums.length)mode='songs'
  items=mode==='menu'?Object.keys(menu()):mode==='albums'?albums:mode==='album'?albums[albumIndex].tracks:tracks()
  index=Math.max(0,Math.min(index,items.length-1))
  const item=items[index], screen=device.querySelector('.display')
  device.querySelector('.status b').textContent=({albums:'Cover Flow',songs:'Все треки',album:albums[albumIndex]?.title,menu:'Меню'})[mode]
  if(mode==='menu'){
   screen.innerHTML='<div class="device-menu">'+Object.entries(menu()).map(([k,v],i)=>
    `<button data-do="${k}" aria-current="${i===index}">${v}<b>›</b></button>`).join('')+'</div>'
   screen.querySelector('[aria-current=true]').scrollIntoView({block:'nearest'})
   return
  }
  if(!item){
   screen.innerHTML=`<button data-do="create" class="no-music">${icon('music')}Добавить музыку</button>`
   return
  }
  const covers=[]
  for(let offset=-2;offset<=2;offset++){
   if(Math.abs(offset)>=items.length)continue
   const x=items[(index+offset+items.length)%items.length]
   const url=x.art||x.artwork||(mode==='album'&&albums[albumIndex].art)
   covers.push(`<button data-offset="${offset}" aria-label="${esc(x.title)}" style="--pos:${offset};--depth:${Math.abs(offset)};--sign:${Math.sign(offset)}">
   ${icon('music')}${url?`<img alt="" draggable="false" src="${esc(url)}" onerror="this.remove()">`:''}</button>`)
  }
  screen.innerHTML=`<div class="covers">${covers.join('')}</div><button data-do="ok" class="caption"><strong>${esc(item.title)}</strong><small>${esc(item.artist??item.artists.join(', '))} · ${index+1} / ${items.length}</small></button>`
 }
 function rotate(n){
  if(layer())return point(n)
  if(items.length<2)return
  const old=new Map([...device.querySelectorAll('[data-offset]')].map(b=>[+b.dataset.offset,getComputedStyle(b).transform]))
  index=((index+n)%items.length+items.length)%items.length
  display()
  if(!matchMedia('(prefers-reduced-motion: reduce)').matches){
   for(const b of device.querySelectorAll('[data-offset]')){
    const from=old.get(+b.dataset.offset+n)
    if(from)b.animate([{transform:from},{transform:getComputedStyle(b).transform}],{duration:245,easing:'ease-out'})
   }
  }
 }
 function command(key){
  if(selected()==='ipod'&&layer()&&innerCommand(key))return
  switch(key){
   case 'settings':settings();break
   case 'prev':previous();break
   case 'toggle':$('#mini-toggle').click();break
   case 'next':$('#sc-next').click();break
   case 'full':full();break
   case 'menu':
    if(mode==='menu')return command('back')
    beforeMenu={mode,index}
    mode='menu';index=0;display();break
   case 'back':
    if(mode==='menu')({mode,index}=beforeMenu)
    else if(mode==='album'){mode='albums';index=albumIndex}
    else if(mode==='songs'&&groupedAlbums().length){mode='albums';index=0}
    else return command('menu')
    display();break
   case 'albums':case 'songs':mode=key;index=0;display();break
   case 'ok':{
    const t=items[index]
    if(!t)return command('create')
    if(mode==='menu')return command(t)
    if(mode==='albums'){albumIndex=index;index=0;mode='album';display();return}
    if(activeTrack?.id===t.id){full();return}
    original=null
    playbackQueue=items.slice()
    playTrack(t,true)
    full()
    transport()
    break
   }
   default:showPage(key)
  }
 }
 device.onclick=e=>{
  const b=e.target.closest('button')
  if(!b||!device.contains(b)||!b.matches('[data-do],[data-offset]'))return
  if(dragged&&e.detail){dragged=false;return}
  if(+b.dataset.offset)rotate(+b.dataset.offset)
  else command(b.dataset.do||'ok')
 }
 // Keep the pointer on its original button so a stationary tap remains a click.
 let gesture,dragged=false
 device.onpointerdown=e=>{
  dragged=false
  const ring=e.target.closest('.wheel')
  if(!ring||!e.isPrimary||e.button!==0)return
  document.activeElement?.blur()
  const r=ring.getBoundingClientRect()
  const x=r.left+r.width/2,y=r.top+r.height/2
  if(Math.hypot(e.clientX-x,e.clientY-y)<r.width*.22)return
  e.target.closest('button, .wheel').setPointerCapture(e.pointerId)
  gesture={id:e.pointerId,x,y,last:Math.atan2(e.clientY-y,e.clientX-x),delta:0}
 }
 device.onpointermove=e=>{
  const g=gesture
  if(!g||e.pointerId!==g.id)return
  const angle=Math.atan2(e.clientY-g.y,e.clientX-g.x)
  const diff=angle-g.last
  g.last=angle
  g.delta+=Math.atan2(Math.sin(diff),Math.cos(diff))
  if(Math.abs(g.delta)>.16)dragged=true
  const steps=Math.trunc(g.delta/.52)
  if(steps){rotate(steps);g.delta-=steps*.52}
 }
 device.onpointerup=device.onpointercancel=()=>{gesture=null}
 device.onwheel=e=>{
  if(e.target.closest('.wheel,.covers')&&e.deltaY){e.preventDefault();rotate(Math.sign(e.deltaY))}
 }
 for(const event of ['play','pause','error','emptied'])audio.addEventListener(event,transport)
 function render(){
  const theme=selected()
  if(document.body.dataset.theme!==theme){
   if(document.body.dataset.theme==='ipod'){
    dismiss()
    for(const {node,anchor} of pagesInPod){node.inert=false;anchor.after(node)}
   }
   document.body.dataset.theme=theme
   device.innerHTML=theme==='ipod'?wheel:theme==='arcade'?arcade:''
   if(theme==='ipod'){
    for(const {node} of pagesInPod)device.querySelector('.pod-pages').append(node)
    lastPage='home';trail=[]
   }
   mode='albums';index=0
  }
  const visible=theme==='ipod'||current==='home'&&theme!=='green'
  document.body.classList.toggle('on-device',visible)
  if(!visible)return
  if(theme==='ipod'){
   if(lastPage!==current){
    if(current==='home')trail=[]
    else if(trail.includes(current))trail=trail.slice(0,trail.indexOf(current))
    else if(lastPage!=='home'&&trail.at(-1)!==lastPage)trail.push(lastPage)
    lastPage=current
    document.querySelectorAll('.pod-focus').forEach(el=>el.classList.remove('pod-focus'))
   }
   syncScreen()
  }
  transport()
 }
 function open(dialog){
  if(dialog.open)return
  if(selected()==='ipod')dialog.show()
  else dialog.showModal()
 }
 return {picker,render,open}
})()
