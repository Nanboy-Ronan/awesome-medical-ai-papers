const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const {test} = require('node:test');
function node() {
  return {value: '', textContent: '', children: [], handlers: {},
    append(...children) { this.children.push(...children); },
    replaceChildren(fragment) { this.children = fragment.children; },
    addEventListener(event, handler) { this.handlers[event] = handler; }};
}
test('method filtering preserves campaign parameters and combines with year filters', async () => {
  const ids = Object.fromEntries(['paper-search','query','venue','year','method','presentation','search-results','result-count','show-more'].map(id => [id,node()]));
  const location = {pathname: '/catalog/', search: '?method=Large+language+models&utm_source=reading-group&utm_campaign=launch', hash: '#catalog'};
  const papers = [
    {title:'Clinical LLM', summary:'Medical reasoning', venue:'ACL', year:2025, methods:['Large language models'], presentations:[], domains:[], url:'https://example.com/llm'},
    {title:'Diffusion MRI', summary:'Image reconstruction', venue:'CVPR', year:2022, methods:['Diffusion models'], presentations:[], domains:[], url:'https://example.com/mri'}
  ];
  const context = {URLSearchParams, location, document: {
    getElementById:id => ids[id], currentScript:{dataset:{catalog:'data/papers.json'}},
    createElement:node, createDocumentFragment:node
  }, history:{replaceState(_a,_b,url) {
    const parsed = new URL(url,'https://example.com');
    Object.assign(location,{pathname:parsed.pathname,search:parsed.search,hash:parsed.hash});
  }}, fetch:async()=>({ok:true,json:async()=>papers})};
  vm.runInNewContext(fs.readFileSync('site/assets/app.js','utf8'),context);
  await new Promise(setImmediate);
  assert.match(ids['result-count'].textContent,/1 matching papers/);
  assert.equal(ids['search-results'].children[0].children[1].children[0].textContent,'Clinical LLM');
  ids.method.value='Diffusion models'; ids.method.handlers.input();
  assert.equal(ids['search-results'].children[0].children[1].children[0].textContent,'Diffusion MRI');
  let params = new URLSearchParams(location.search);
  assert.equal(params.get('method'),'Diffusion models');
  assert.equal(params.get('utm_source'),'reading-group');
  assert.equal(params.get('utm_campaign'),'launch');
  ids.year.value='2025'; ids.year.handlers.input();
  assert.match(ids['result-count'].textContent,/0 matching papers/);
  ids.method.value=''; ids.year.handlers.input();
  assert.match(ids['result-count'].textContent,/1 matching papers/);
  assert.equal(new URLSearchParams(location.search).has('method'),false);
  assert.equal(location.hash,'#catalog');
});
