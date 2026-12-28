const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
class Element {
  constructor(){this.attrs={};this.children=[];this.style={};}
  replaceChildren(){this.children=[];}
  setAttribute(k,v){this.attrs[k]=v;}
  addEventListener(){}
  insertBefore(node,before){const i=this.children.indexOf(before);this.children.splice(i<0?this.children.length:i,0,node);}
}
const elements=new Map([['world',new Element()],['lines-layer',new Element()]]);
elements.get('world').children.push(elements.get('lines-layer'));
const context=vm.createContext({mapAreas:[],data:{},$:id=>elements.get(id)||null,
  svg:(tag,attrs,parent)=>{const e=new Element();e.tag=tag;e.attrs=attrs;if(attrs.id)elements.set(attrs.id,e);if(parent)parent.children.push(e);return e;}});
const source=fs.readFileSync('static/app.js','utf8');
vm.runInContext(source.slice(source.indexOf('function areaLayer()'),source.indexOf('function status(')),context);
const run=code=>vm.runInContext(code,context);
run(`data={mapAreaList:[{areaName:'area_a',areaCode:'A',vertices:[{x:'1',y:'2'},{x:5,y:2},{x:5,y:6},{x:1,y:6},{x:1,y:2}]}]};renderAreas(1);`);
assert.equal(run('mapAreas.length'),1);
const layer=elements.get('areas-layer'),group=layer.children[0];
assert.equal(elements.get('world').children[0],layer,'Area layer must stay below paths and points');
assert.equal(group.children[0].attrs.points,'1,-2 5,-2 5,-6 1,-6 1,-2','Map Y axis must match points');
assert.equal(group.children[1].textContent,'area_a');
assert.ok(group.children[1].attrs.y < -6,'Area name must be outside and above the top border');
assert.ok(group.children[1].attrs.x >= 1 && group.children[1].attrs.x < 2,'Area name stays aligned to the left border');
assert.equal(group.attrs['pointer-events'],'all','Area polygon must accept clicks');
assert.equal(group.attrs.role,'button');
run(`data={mapAreaList:[{vertices:[{x:0,y:0},{x:null,y:1},{x:2,y:2}]},{vertices:[{x:0,y:0},{x:1,y:1},{x:2,y:2}]}]};renderAreas(1);`);
assert.equal(layer.children.length,0,'Invalid or degenerate polygons must be skipped');
run('data={};renderAreas(1)');assert.equal(layer.children.length,0,'Maps without areas must still load');
assert.equal(elements.get('areas-layer'),layer,'Do not duplicate SVG layers');
console.log('Area UI: coordinate alignment, layer order, labels, invalid geometry and old HTML recovery passed.');
