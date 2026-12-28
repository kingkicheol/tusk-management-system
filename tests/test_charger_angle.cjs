const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('static/app.js','utf8'),context=vm.createContext({});
vm.runInContext(source.slice(source.indexOf('function chargerAngle('),source.indexOf('function chargerSymbol(')),context);
function angle(neighbour,extra={}) {
  context.point={dataCode:'C',dataType:10,x:0,y:0};
  context.nodes=new Map([['N',{dataCode:'N',dataType:1,...neighbour}]]);
  context.lines=[{nodeStart:'N',nodeEnd:'C',...extra}];
  return vm.runInContext('chargerAngle(point,lines,nodes)',context);
}
assert.equal(angle({x:-2,y:0}),90,'Horizontal entry requires vertical charger');
assert.equal(angle({x:0,y:2}),0,'Vertical entry requires horizontal charger');
assert.ok(Math.abs(angle({x:2,y:2})-45)<1e-8);
assert.equal(angle({x:-2,y:0},{nodeStart:'C',nodeEnd:'N'}),90,'Reverse edge must align identically');
assert.equal(angle({x:-2,y:0},{controlPoints:[{x:-1,y:2},{x:0,y:1}]}),0,'Use the curve tangent at the charger');
assert.equal(angle({x:-2,y:0},{isDelete:true}),0,'Deleted links must not determine alignment');
assert.equal(angle({x:0,y:0}),0,'Coincident points must not produce invalid rotation');
console.log('Charger alignment: horizontal, vertical, diagonal, reverse and curved entry passed.');
