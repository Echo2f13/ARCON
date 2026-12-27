/* Every moment of the design: what is said, which tasks run, and what the orb does. The words and tasks are samples. */
const yes=(...b)=>`<div class="yn">${b.map(x=>`<button type="button">${x}</button>`).join('')}</div>`;
const calm=(...b)=>yes(...b).replace('yn"','yn calm"');
const spell=s=>s.split(' ').map(w=>`<span class="w">${w}</span>`).join(' ');
/* tasks: did = steps that are finished, now = the step it is on. ARCON does not know how many are still to come. */
const task={
  tabs:t=>({id:'tabs',slot:'r1',name:'E-ink tablets',...(t<2.6?{did:1,now:'Reading a review'}:t<6?{did:2,now:'Looking up prices'}:{did:3,now:'Comparing the three best'}),steps:['Found 14 models','Read 3 reviews']}),
  trip:t=>({id:'trip',slot:'l1',name:'Weekend at the sea',...(t<4.2?{did:1,now:'Looking up trains'}:{did:2,now:'Looking for a room'}),steps:['Checked the weather']}),
  plan:()=>({id:'plan',slot:'r2',name:'10K training plan',did:1,now:'Looking up a schedule',steps:['Read your notes']}),
  wait:()=>({id:'wait',slot:'l2',name:'Bike repair',kind:'wait',did:0,now:'Waits for its turn'}),
  vol:t=>({id:'vol',slot:'r2',name:'Volume to 40%',end:'phone',did:t>1.6?1:0,kind:t>1.6?'done':'',now:t>1.6?'Done on your phone':'On your phone'})
};
const TRIP='<p>Saturday looks dry, with 19 degrees and light wind. Sunday afternoon brings rain.</p><p>The direct train leaves at 8:10 and arrives at 10:45. Going back, the 17:20 on Sunday still has seats.</p><p>Two rooms fit your budget. The one by the harbour has breakfast; the other is quieter and 15 minutes from the beach.</p><p>I would take the harbour room and do the cliff walk on Saturday, before the rain.</p>';
const TALK='<p class="you">Compare e-ink tablets for me and plan a weekend at the sea.</p><p><b>ARCON, 9:24</b>Okay, I\'m on both. I\'ll tell you when they\'re ready.</p><p class="you">How many grams are in an ounce?</p><p><b>ARCON, 9:25</b>About 28.35 grams.</p><p><b>ARCON, 9:31</b>I\'m done with the tablets. Three fit your budget, and the lightest weighs 375 grams.</p>';
const SET=`<div class="set"><label>Voice <select id="s1"><option>George</option><option>Emma</option></select></label><label>Answer only to its name <input id="s2" type="checkbox" checked></label><label>Answer only my voice <input id="s3" type="checkbox" checked></label><label>Hide in full-screen games <input id="s4" type="checkbox" checked></label><label>Size <input id="s5" type="range" value="55"></label><label>Shade behind it <input id="s6" type="range" value="70"></label><label>Key to call it <kbd>Ctrl + Alt + A</kbd></label></div>`;
const FIELD=(t='')=>`<div class="field"><input type="text" aria-label="Message to ARCON" placeholder="Type a message" value="${t}"><button type="button" aria-label="Send"><svg viewBox="0 0 24 24"><path d="M12 19V5M6 11l6-6 6 6"/></svg></button></div>`;
const KEYS={type:['Type','M4 7h16v10H4zM8 14h8M7.500 10.500h.1M12 10.500h.1M16.500 10.500h.1'],mic:['Mute mic','M12 4a2.500 2.500 0 0 1 2.500 2.500v5a2.500 2.500 0 0 1-5 0v-5A2.500 2.500 0 0 1 12 4M6 11a6 6 0 0 0 12 0M12 17v3'],voice:['Voice off','M5 10v4h3l4 4V6L8 10zM16 9a4 4 0 0 1 0 6M18.500 6.500a8 8 0 0 1 0 11'],talk:['Conversation','M5 5h14v10H11l-4 4v-4H5z'],set:['Settings','M5 8h8M17 8h2M5 16h2M11 16h8M15 6v4M9 14v4']};
const key=k=>`<i><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${KEYS[k][1]}"/></svg></i><b>${KEYS[k][0]}</b>`;
const speak=(end=5.5)=>t=>t<end?'speak':'success', ask=t=>t<2.4?'speak':'listen', hear=t=>t<.6?'wake':'listen';

const MOMENTS={
pc:[
 ['Everyday',[
  {id:'quiet',label:'Quiet',secs:4,look:'idle',R:.044,shade:'small',about:'A small, faint orb floats where you left it, and clicks go through it. Say "ARCON", press the key you chose, or rest the mouse on it. In full-screen games it hides.'},
  {id:'listening',label:'Listening',secs:5.5,look:hear,R:.15,cap:spell('Compare e-ink tablets for me, plan a weekend at the sea, and set my phone to 40 percent.'),rate:4.6,from:.7,about:'The orb grows and your words appear as you say them. It moves with your voice.'},
  {id:'working',label:'Working',secs:9,look:'normal',R:.112,nerves:t=>[task.tabs(t),task.trip(t),...(t<6.5?[task.vol(t)]:[])],about:'Every task gets its own nerve. Each finished step adds a knot, and the bright tip is what it is doing now. Something done on your phone ends in a small phone.'},
  {id:'tucked',label:'Tucked away',secs:5,look:'normal',R:.052,shade:'small',tuck:true,nerves:t=>[task.tabs(7),task.trip(5),task.plan()],about:'After a few seconds it folds up so that you can go on working. The short nerves and their knots still show what is going on.'},
  {id:'answering',label:'Answering',secs:6.5,look:speak(4.8),R:.14,cap:spell('It is 19 degrees and dry at the coast on Saturday. Rain comes on Sunday afternoon.'),rate:3.6,from:.3,about:'The orb moves with its voice, and the words stay for a moment so that you can read along.'}]],
 ['While it works',[
  {id:'between',label:'A question in between',secs:6.5,look:t=>t<2.2?hear(t):t<5.6?'speak':'normal',R:.13,dim:true,nerves:t=>[task.tabs(7),task.trip(5)],cap:t=>t<2.3?'How many grams are in an ounce?':'About 28.35 grams.',about:'You can ask something else at any time. The tasks step back but do not stop.'},
  {id:'doing',label:'What are you doing?',secs:8,look:speak(6),R:.105,list:true,nerves:t=>[task.tabs(3),task.trip(3),task.plan(),task.wait()],about:'Ask, or click the orb, and it unfolds everything: what is finished and what it is doing now. Three tasks run at once; a fourth waits for its turn.'},
  {id:'asking',label:'Needs your yes',secs:6.5,look:ask,R:.115,dim:true,capAt:'files',cap:'48 old installers. Move them to the Recycle Bin?'+yes('Yes, move them','Keep them'),nerves:t=>[{id:'files',slot:'l1',name:'Downloads',kind:'ask',did:2,now:'Needs your yes'},task.tabs(7)],about:'The nerve turns amber and the question hangs on it. Say yes or no, or click.'},
  {id:'finished',label:'Finished',secs:6.5,look:t=>t<.4?'normal':t<4.6?'speak':'success',R:.125,nerves:t=>[...(t<2.2?[{...task.tabs(7),kind:'done',did:4,now:'Done'}]:[]),task.trip(5)],cap:"I'm done with the tablets. Three fit your budget, and the lightest weighs 375 grams."+calm('Open the note','Thanks'),about:'Light runs back into the orb, the nerve draws in, and it tells you the result by itself.'},
  {id:'long',label:'Long answer',secs:7,look:speak(5.5),R:.115,panel:`<h2>Weekend at the sea</h2><div class="text">${TRIP}</div>${calm('Open the note','Read it to me')}`,about:'It says the short version. The whole text hangs on a nerve of its own until you close it.'}]],
 ['Now and then',[
  {id:'timer',label:'Timer',secs:6,look:t=>t<.7?'wake':(t%2.4<.7?'wake':'listen'),R:.13,ring:true,cap:'Your tea is ready.'+yes('Stop','5 more minutes'),about:'Amber rings spread from the orb until you answer. "Stop" or "five more minutes" works by voice as well.'},
  {id:'failed',label:'Something failed',secs:6,look:t=>t<2.6?'error':'speak',R:.115,capAt:'trip',cap:"I couldn't find the train times. The site didn't answer."+calm('Try again','Leave it'),nerves:t=>[{...task.trip(1),kind:'broken',now:'Stopped here'},task.tabs(7)],about:'The nerve frays where it stopped, so you see which step failed. The rest goes on.'},
  {id:'away',label:'Server away',secs:5.5,look:speak(3.6),R:.115,cap:"I can't reach the home server. This PC answers until it is back.",about:'If the server is away, the PC takes over by itself. You are told once, and again when the server is back.'},
  {id:'asleep',label:'Asleep',secs:4.5,look:'idle',R:.044,alpha:.4,shade:'small',cap:t=>t<3.4?'Asleep. Say "ARCON" to wake me.':'',small:true,about:'After "go to sleep" the orb is only a shadow. It hears nothing but its name.'}]],
 ['By hand',[
  {id:'controls',label:'Controls',secs:6,look:'listen',R:.1,keys:['type','mic','voice','talk','set'],cap:'This PC: processor 18%, memory 61%, graphics 9%, battery 84%',small:true,about:'Rest the mouse on the orb and its controls grow out of it. When you move away, they draw back in.'},
  {id:'typing',label:'Type instead',secs:5,look:'listen',R:.11,cap:FIELD('Remind me at six to call the bank'),about:'For when you cannot talk. The answer appears as text, and it stays silent if you turned the voice off.'},
  {id:'talk',label:'Conversation',secs:6,look:'listen',R:.1,panel:`<h2>Conversation</h2><div class="text talk">${TALK}</div>${FIELD().replace('class="field"','class="field" style="width:100%"')}`,about:'What was said, also what you said on the phone. You can scroll back, copy and type.'},
  {id:'settings',label:'Settings',secs:6,look:'listen',R:.1,panel:`<h2>Settings</h2>${SET}${calm('Stop ARCON on this PC').replace('calm','calm plain')}`,about:"Everything the web page can set today, plus the HUD's size, its shade and its key."}]]],
phone:[
 ['Everyday',[
  {id:'quiet',label:'Quiet',secs:3.5,look:'idle',orb:'off',about:'Nothing on the screen. Hold the power button, or say "ARCON" if listening all the time turns out well on your phone.'},
  {id:'listening',label:'Listening',secs:6.5,look:hear,orb:'low',soft:'half',run:true,html:`<div class="say low">${spell('Compare e-ink tablets for me and plan a weekend at the sea.')}</div>`,rate:4.6,from:1.4,about:'Light runs from the power button around both sides and gathers into the orb. The background goes soft, and your words appear above.'},
  {id:'working',label:'Working',secs:8,look:'normal',orb:'cam',tasks:t=>[task.tabs(t),task.trip(t)],chip:t=>task.tabs(t).now,about:'The orb moves up around the camera, and the screen is yours again. Each task is an arc, and each finished step is a dot on it.'},
  {id:'answering',label:'Answering',secs:6.5,look:speak(4.8),orb:'low',soft:'half',html:`<div class="say low">${spell('It is 19 degrees and dry at the coast on Saturday. Rain comes on Sunday afternoon.')}</div>`,rate:3.6,from:.4,about:'The orb drops back down and speaks. Swipe down, or just go on using the phone, to send it away.'},
  {id:'lock',label:'Lock screen',secs:6,look:speak(4.5),orb:'low',soft:'half',locked:true,html:`<div class="say low">Your next reminder is private. Unlock the phone and I will read it.</div>`,about:'It works on the lock screen too. Your notes, messages and files wait until the phone is unlocked.'}]],
 ['While it works',[
  {id:'between',label:'A question in between',secs:6.5,look:t=>t<2.6?hear(t):'speak',orb:'low',soft:'half',run:true,tasks:t=>[task.tabs(7),task.trip(5)],html:t=>`<div class="say low">${t<2.8?'How many grams are in an ounce?':'About 28.35 grams.'}</div>`,about:'The tasks stay at the camera while the orb comes down to answer.'},
  {id:'doing',label:'What are you doing?',secs:7,look:'normal',orb:'cam',tasks:t=>[task.tabs(3),task.trip(3),task.plan()],html:()=>`<div class="card top in"><div class="list">${[task.tabs(3),task.trip(3),task.plan(),task.wait()].map(k=>`<div><b>${k.name}</b><span>${k.now}</span></div>`).join('')}</div>${calm('Open conversation')}</div>`,about:'Tap the orb at the camera, or ask. A card opens with every task and what it is doing now.'},
  {id:'asking',label:'Needs your yes',secs:6.5,look:ask,orb:'cam',warm:true,tasks:t=>[{...task.tabs(7),kind:'ask'},task.trip(5)],html:`<div class="card top in">48 old installers on your laptop. Move them to the Recycle Bin?${yes('Yes, move them','Keep them')}</div>`,about:'The camera ring turns amber and a card opens. Say yes or no, or tap.'},
  {id:'finished',label:'Finished',secs:6,look:t=>t<4?'speak':'success',orb:'cam',tasks:t=>[task.trip(5)],html:`<div class="card top in">I'm done with the tablets. Three fit your budget, and the lightest weighs 375 grams.${calm('Show it','Later')}</div>`,about:'It tells you by itself. If the phone is silent or in your pocket, it comes as a normal notification.'},
  {id:'long',label:'Long answer',secs:7,look:speak(5.5),orb:'sheet',soft:'full',html:`<div class="sheet"><h2>Weekend at the sea</h2><div class="text">${TRIP}</div>${calm('Open the note','Read it to me')}</div>`,about:'The whole screen goes soft, the orb moves to the top, and you can scroll the text.'}]],
 ['Now and then',[
  {id:'timer',label:'Timer',secs:6,look:t=>t%2.4<.7?'wake':'listen',orb:'low',soft:'half',pulse:true,html:`<div class="say low">Your tea is ready.${yes('Stop','5 more minutes')}</div>`,about:'The edges pulse in amber until you answer, also on the lock screen.'},
  {id:'failed',label:'Something failed',secs:6,look:t=>t<2.6?'error':'speak',orb:'low',soft:'half',tasks:t=>[task.tabs(7)],html:`<div class="say low">I couldn't find the train times. The site didn't answer.${calm('Try again','Leave it')}</div>`,about:'It says which step failed and what you can do. The other task goes on.'},
  {id:'away',label:'Home out of reach',secs:5.5,look:'idle',orb:'low',soft:'half',alpha:.6,html:`<div class="say low">I can't reach home right now. I'll keep trying.${calm('Try now')}</div>`,about:'The phone needs the way home to think. Reminders that are already on the phone still ring.'}]],
 ['By hand',[
  {id:'controls',label:'Hold the orb',secs:6,look:'listen',orb:'low',soft:'half',keys:['type','voice','talk','set'],about:'Hold the orb and the same controls appear as on the PC.'},
  {id:'typing',label:'Type instead',secs:5,look:'listen',orb:'mid',soft:'half',html:`<div class="say low" style="bottom:330px">${FIELD('Call the bank at six')}</div>`,about:'The orb makes room for the keyboard. The space below the field is left for it.'},
  {id:'talk',label:'Conversation',secs:6,look:'listen',orb:'sheet',soft:'full',html:`<div class="sheet"><h2>Conversation</h2><div class="text talk">${TALK}</div>${FIELD().replace('class="field"','class="field" style="width:100%"')}</div>`,about:'The same conversation as on the PC, wherever you said it.'}]]],
both:[
 ['Together',[
  {id:'to-phone',label:'Laptop to phone',secs:8,about:'You say to the laptop: "Set my phone to 40 percent." A device you name always wins, whichever one heard you.',
   pc:{look:t=>t<2.6?hear(t):t<4?'normal':'speak',R:.12,cap:t=>t<2.6?'Set my phone to 40 percent.':t<4.4?'':'Your phone is at 40 percent.',nerves:t=>t>2.6?[{id:'out',slot:'out',name:'Volume to 40%',end:'phone',did:t>4?1:0,kind:t>4?'done':'',now:'On your phone'}]:[]},
   phone:{look:'idle',orb:'off',side:t=>t>3.2&&t<6.6?1:0,vol:t=>t<3.2?null:t<3.8?.75:.4,chip:t=>t>3.6?'Volume 40%, from your laptop':''}},
  {id:'to-laptop',label:'Phone to laptop',secs:8,about:'You say to the phone: "Open the training plan on my laptop." The laptop shows what it was asked, and by whom.',
   phone:{look:t=>t<2.8?hear(t):'speak',orb:'low',soft:'half',run:true,html:t=>`<div class="say low">${t<3?'Open the training plan on my laptop.':'It is open on your laptop.'}</div>`},
   pc:{R:.05,shade:'small',look:'idle',nerves:t=>t>2.8?[{id:'in',slot:'in',name:'Training plan',did:t>3.8?1:0,kind:t>3.8?'done':'',now:t>3.8?'Open, asked from your phone':'Opening, asked from your phone'}]:[],doc:t=>t>3.8}},
  {id:'both-hear',label:'Both hear you',secs:6.5,about:'If both hear the name, only the one that heard you best answers. The other goes dark again at once.',
   pc:{look:t=>t<3?hear(t):'speak',R:t=>t<.3?.05:.13,cap:t=>t<3?'What is the weather at the sea on Saturday?':'19 degrees and dry, with light wind.'},
   phone:{look:'idle',orb:t=>t<1?'peek':'off',side:t=>t<1?.6:0}},
  {id:'follow-up',label:'Follow-up',secs:7,about:'"A bit louder" goes to the device you meant last, here the phone. You do not have to name it again.',
   pc:{look:t=>t<2.2?hear(t):t<3.4?'normal':'speak',R:.12,cap:t=>t<2.4?'A bit louder.':t<3.8?'':'Your phone is at 50 percent.',nerves:t=>t>2.2?[{id:'out',slot:'out',name:'Volume to 50%',end:'phone',did:t>3.2?1:0,kind:t>3.2?'done':'',now:'On your phone'}]:[]},
   phone:{look:'idle',orb:'off',side:t=>t>2.6&&t<5.6?1:0,vol:t=>t<2.6?.4:.5,chip:t=>t>3?'Volume 50%, from your laptop':''}}]]]
};
