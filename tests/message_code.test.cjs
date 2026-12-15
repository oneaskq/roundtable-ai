const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const script = fs.readFileSync(path.join(__dirname,"../static/message-code.js"),"utf8");
const context = {window:{}};
vm.runInNewContext(script,context);
const {linesOf} = context.window.RoundtableCode;

function inspect(source,label) {
  const lines=linesOf(source,label);
  assert.equal(lines.map(row=>row.map(p=>p[1]).join("")).join("\n"),source);
  return lines.flat().filter(p=>p[0]).map(p=>p[0]+":"+p[1]).join("\n");
}

test("monochrome accents are lossless and comment signs inside strings stay in the string",()=>{
  const py='def main():\n\t"""中文\n  # 🎈\n"""\n\n\treturn "星号 * # 不注释"  # 备注\n';
  assert.equal(inspect(py,"Python"),
    'word:def\nstring:"""中文\nstring:  # 🎈\nstring:"""\nword:return\nstring:"星号 * # 不注释"\ncomment:# 备注');
  const js='const x = "https://example.test";\n/* 1\n * 2 */ let name = `你好\n世界`; // 3';
  assert.equal(inspect(js,"JavaScript"),
    'word:const\nstring:"https://example.test"\ncomment:/* 1\ncomment: * 2 */\nword:let\nstring:`你好\nstring:世界`\ncomment:// 3');
  assert.equal(inspect('{"items":[true,null,"return","a\\"b"]}',"JSON"),
    'string:"items"\nword:true\nword:null\nstring:"return"\nstring:"a\\"b"');
  for(const label of ["C","代码","文本","HTML","构造的语言"])
    assert.equal(inspect('if a:\n  return "<button>test</button>"\n\n',label),"");
  assert.doesNotMatch(script,/\b(?:innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval|fetch|XMLHttpRequest|Function)\b/);
});

test("large or token-dense inputs fall back to a single text node",()=>{
  assert.equal(linesOf("x".repeat(48001),"Python"),null);
  assert.equal(linesOf("x\n".repeat(600),"Python"),null);
  assert.equal(linesOf("return ".repeat(2100),"JavaScript"),null);
  for(const label of ["Python","JavaScript","JSON","TypeScript"]) {
    for(const text of ['\\\\', '"""""', '"""a\n\nb\n"""\n', '/*\n/\n*/', 'if("", "\\\\")\n', "\n\n ", "😄 <script> *a* $x$ \t "])
      inspect(text,label);
  }
});

test("random multiline fragments keep every original byte in each displayed language",()=>{
  const alphabet = Array.from(" {}[]$/'\"`\\\n\t#*^_~ abc123中文🐈𐌀");
  let state=72931;
  const index=()=>{ state=(Math.imul(state,1664525)+1013904223)>>>0;return state%alphabet.length; };
  for(let i=0;i<240;i++) {
    const text=Array.from({length:i+1},()=>alphabet[index()]).join("");
    for(const label of ["Python","JavaScript","JSON","SQL"]) inspect(text,label);
  }
});
