// Run with node --test tests/recognition.test.js
const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const api = {}
vm.runInNewContext(fs.readFileSync(__dirname+'/../portal/static/recognition.js','utf8'),api)
test('numbered rooms, fractional inches, open areas and furniture dimensions',()=>{
 const labels=[[150,140,'BEDROOM 4'],[150,165,'12-3 1/2 X 10-0'],[180,220,'60" x 36"'],
               [420,350,'GREAT ROOM'],[422,370,'16-2 X 8']]
 const tags=api.planTags(labels,['Bedroom','Great room'])
 assert.equal(tags.length,2)
 assert.equal(tags[0].kind,'Bedroom')
 assert.equal(tags[0].d.w,12+3.5/12)
 assert.equal(tags[1].d.h,8)
})
test('previously indexed PDF with separated text fragments',()=>{
 const tags=api.planTags([[150,140,'PRIMARY'],[250,140,'BEDROOM'],[165,165,'12-4'],
  [209,165,'1/2'],[256,165,'9-2']],['Primary bedroom','Bedroom'])
 assert.equal(tags.length,1)
 assert.equal(tags[0].kind,'Primary bedroom')
})
test('locates wall faces around a displaced label despite a central island',()=>{
 const w=500,h=400,px=new Uint8Array(4*w*h).fill(255)
 for(let x=50;x<=450;x++)for(let y=50;y<=350;y++){
  if(x===50||x===450||y===50||y===350||(x>=120&&x<=300&&y===125))px.fill(0,4*(y*w+x),4*(y*w+x)+3)
 }
 const result=api.fitTag({x:280,y:180,label:'Kitchen',kind:'Kitchen',d:{w:16,h:12}},px,w,h,1/25)
 assert.deepEqual([...result.box],[50,50,450,350])
})
