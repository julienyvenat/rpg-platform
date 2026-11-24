// Actual isolated HTTPS/Hub/WS party-chat acceptance. No AI request is submitted.
import {chromium} from 'playwright-core';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
const root=process.env.RPG_E2E_ROOT||path.resolve(path.dirname(new URL(import.meta.url).pathname),'../../rpg-platform-test');
if(path.basename(root)!=='rpg-platform-test')throw Error('Isolated test directory required');
const world=JSON.parse(fs.readFileSync(root+'/.local/world.json')),users=JSON.parse(fs.readFileSync(root+'/.local/e2e-users.json'));
const out=root+'/e2e/results/chat-'+Date.now();fs.mkdirSync(out,{recursive:true});
const checks=[];const check=(name,ok)=>{checks.push({name,ok});console.log((ok?'PASS ':'FAIL ')+name);if(!ok)throw Error(name);};
const candidates=fs.readdirSync(os.homedir()+'/.cache/ms-playwright').filter(n=>/^chromium-\d+$/.test(n)).sort().reverse();
const exe=candidates.map(n=>os.homedir()+'/.cache/ms-playwright/'+n+'/chrome-linux64/chrome').find(p=>fs.existsSync(p));
const browser=await chromium.launch({executablePath:exe,headless:true,args:['--host-resolver-rules=MAP *.jdr.test:443 127.0.0.1:18443','--ignore-certificate-errors']});
const aiPosts=[],frames={gm:[],player:[]},pages={};
try{
 for(const [who,user] of [['gm','e2e-mj'],['player','e2e-joueur']]){
  const context=await browser.newContext({ignoreHTTPSErrors:true,viewport:{width:390,height:844}}),page=await context.newPage();pages[who]=page;page.setDefaultTimeout(60000);
  page.on('request',r=>{if(r.method()==='POST'&&new URL(r.url()).pathname.endsWith('/actions'))aiPosts.push(who);});
  page.on('websocket',ws=>ws.on('framereceived',frame=>{try{const e=JSON.parse(String(frame.payload));if(e.type==='chat.message')frames[who].push(e);}catch{}}));
  await page.goto('https://hub.jdr.test/login');await page.locator('input:not([type=password])').first().fill(user);await page.locator('input[type=password]').fill(users[user]);await page.locator('form button').first().click();await page.waitForURL('**/dashboard');
  await page.goto('https://table.jdr.test/sessions/'+world.session);await page.getByRole('button',{name:'Rejoindre la session',exact:true}).click();await page.locator('.connection.live').waitFor();check(who+': Hub SSO et WebSocket authentifiés',true);
 }
 const gm=pages.gm,player=pages.player,stamp=Date.now();
 const message='Échange de groupe '+stamp,aside='Hors-jeu '+stamp+' <img src=x onerror="window.chatXss=1">',reply='Pause confirmée '+stamp;
 await player.bringToFront();await player.getByLabel('Votre message',{exact:true}).fill(message);await player.getByRole('button',{name:'Envoyer le message',exact:true}).click();await player.getByText(message,{exact:true}).waitFor();
 await gm.bringToFront();await gm.getByText(message,{exact:true}).waitFor();check('Message joueur reçu une fois par le MJ',await gm.getByText(message,{exact:true}).count()===1);
 await player.bringToFront();await player.getByRole('button',{name:/# Hors-jeu/}).click();await player.getByLabel('Votre message',{exact:true}).fill(aside);await player.getByRole('button',{name:'Envoyer le message',exact:true}).click();await player.getByText(aside,{exact:true}).waitFor();
 await gm.bringToFront();check('Hors-jeu absent du salon Aventure',await gm.getByText(aside,{exact:true}).count()===0);await gm.getByRole('button',{name:/# Hors-jeu/}).click();await gm.getByText(aside,{exact:true}).waitFor();check('Texte échappé sans exécution HTML',!await gm.evaluate('window.chatXss'));
 await gm.getByLabel('Votre message',{exact:true}).fill(reply);await gm.getByRole('button',{name:'Envoyer le message',exact:true}).click();await gm.getByText(reply,{exact:true}).waitFor();
 await player.bringToFront();await player.getByText(reply,{exact:true}).waitFor();check('Réponse du MJ reçue par le joueur',true);
 await player.reload();await player.locator('.connection.live').waitFor();await player.getByRole('button',{name:/# Hors-jeu/}).click();await player.getByText(reply,{exact:true}).waitFor();check('Historique durable après rechargement, sans doublon',await player.getByText(reply,{exact:true}).count()===1&&await player.getByText(aside,{exact:true}).count()===1);
 check('Aucun tour IA déclenché par les conversations',aiPosts.length===0);check('Interface mobile sans débordement',await player.evaluate('document.documentElement.scrollWidth<=innerWidth'));
 await player.screenshot({path:out+'/chat-390.png',fullPage:true});
}catch(error){checks.push({name:'exception',ok:false,detail:String(error).slice(0,300)});console.log('FAIL',String(error).slice(0,300));}
finally{await browser.close();fs.writeFileSync(out+'/results.json',JSON.stringify({checks},null,2));console.log('CHAT RESULTS',out);}
if(checks.some(c=>!c.ok))process.exitCode=1;
