/* Naiwa presentation only. Existing TCP actions remain the source of truth. */
const naiwaAssets = {
  wave: 'assets/naiwa-wave.png',
  portrait: 'assets/naiwa-portrait.png',
  thinking: 'assets/naiwa-thinking.png'
};
function naiwaImage(pose = 'portrait', cls = '', alt = '奶蛙') {
  const img = document.createElement('img');
  img.src = naiwaAssets[pose]; img.alt = alt; img.className = `naiwa-image ${cls}`;
  img.draggable = false;
  return img;
}
function naiwaNod(node) {
  if (document.documentElement.classList.contains('quiet-motion') || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  node.classList.remove('naiwa-nod');
  requestAnimationFrame(() => node.classList.add('naiwa-nod'));
  node.addEventListener('animationend', () => node.classList.remove('naiwa-nod'), {once:true});
}
function naiwaPanel() {
  const hero = el('div', 'naiwa-panel-hero');
  const friend = button('', 'naiwa-friend', () => naiwaNod(friend));
  friend.setAttribute('aria-label', '和奶蛙打个招呼');
  friend.append(naiwaImage('thinking'));
  hero.append(el('span','naiwa-kicker','你的讨论搭子'), friend,
    el('h4','','想法有点多？交给我。'), el('p','','一起聊，我来帮你理一理。'));
  return hero;
}
const naiwaMood = {label:'准备好啦，想先聊点什么？', waiting:false, revision:0};
function syncNaiwaMood() {
  const status = $('naiwa-status');
  if (status) status.textContent = naiwaMood.label;
  document.querySelector('.naiwa-friend')?.classList.toggle('waiting',naiwaMood.waiting);
}
function setNaiwaStatus(text, waiting=false) {
  naiwaMood.label=text;naiwaMood.waiting=waiting;naiwaMood.revision++;
  syncNaiwaMood();
}
async function naiwaSticker(pose, name) {
  if ($('image-button').disabled) {toast('当前无法发送图片，请检查连接或禁言状态。',true);return;}
  const generation=state.generation, key=state.active;
  const response=await fetch(naiwaAssets[pose]);
  if(!response.ok)throw new Error('奶蛙素材加载失败');
  const bitmap=await createImageBitmap(await response.blob());
  // Encode a small sendable copy; the bundled high-resolution original is kept intact.
  const canvas=document.createElement('canvas');
  const ratio=Math.min(1,480/Math.max(bitmap.width,bitmap.height));
  canvas.width=Math.round(bitmap.width*ratio);canvas.height=Math.round(bitmap.height*ratio);
  canvas.getContext('2d').drawImage(bitmap,0,0,canvas.width,canvas.height);bitmap.close();
  const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/webp',.88));
  if(!blob)throw new Error('表情读取失败');
  if(state.generation!==generation||state.active!==key) {toast('会话已切换，请重新选择表情。');return;}
  if($('image-button').disabled)throw new Error('当前无法发送图片');
  $('emoji-picker').hidden=true;
  await chooseImage(new File([blob],`奶蛙-${name}.webp`,{type:blob.type}));
}
function initNaiwa() {
  let quiet=false;
  try{quiet=localStorage.getItem('smartchat.quiet-motion')==='true';}catch{}
  const toggle=$('motion-toggle');
  function apply(){document.documentElement.classList.toggle('quiet-motion',quiet);toggle.setAttribute('aria-pressed',String(quiet));toggle.title=quiet?'开启角色动效':'关闭角色动效';}
  apply();toggle.onclick=()=>{quiet=!quiet;apply();try{localStorage.setItem('smartchat.quiet-motion',String(quiet));}catch{}toast(quiet?'已关闭角色动效':'已开启角色动效');};
  $('hero-friend').onclick=()=>naiwaNod($('hero-friend'));
  const picker=$('emoji-picker');
  const tabs=el('div','sticker-tabs'), stickers=el('div','sticker-grid'), emojis=el('div','emoji-grid');
  const frogTab=button('奶蛙表情','active',()=>select(true)), emojiTab=button('常用表情','',()=>select(false));
  function select(frog){stickers.hidden=!frog;emojis.hidden=frog;frogTab.classList.toggle('active',frog);emojiTab.classList.toggle('active',!frog);frogTab.setAttribute('aria-pressed',String(frog));emojiTab.setAttribute('aria-pressed',String(!frog));}
  tabs.append(frogTab,emojiTab);
  for(const [pose,name] of [['wave','来啦'],['portrait','蛙？'],['thinking','让我想想']]){
    const b=button('','sticker-item',async()=>{b.disabled=true;try{await naiwaSticker(pose,name);}catch(e){toast(e.message,true);}finally{b.disabled=false;}});
    b.setAttribute('aria-label',`预览奶蛙表情：${name}`);b.append(naiwaImage(pose,'',name),el('span','',name));stickers.append(b);
  }
  for(const emoji of ['😊','😂','👋','👍','❤️','🎉','🤔','👏','🔥','😎','✅','🌿','😁','😭','🙌','✨','☕','💡']){
    const b=button(emoji,'',()=>{const n=$('message-input');n.setRangeText(emoji,n.selectionStart,n.selectionEnd,'end');updateInput();n.focus();picker.hidden=true;});b.setAttribute('aria-label',emoji);emojis.append(b);
  }
  picker.replaceChildren(tabs,stickers,emojis,el('p','sticker-note','选一只奶蛙，预览后发送'));select(true);
  document.addEventListener('pointerdown',e=>{if(!picker.contains(e.target)&&!$('emoji-button').contains(e.target))picker.hidden=true;});
  document.addEventListener('keydown',e=>{if(e.key==='Escape')picker.hidden=true;});
}
