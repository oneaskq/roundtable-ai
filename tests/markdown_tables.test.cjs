const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '..', 'static', 'message-format.js'), 'utf8');

class Element {
  constructor(tag, text = '') { this.tag = tag; this.textContent = text; this.children = []; this.className = ''; }
  append(...nodes) { this.children.push(...nodes); }
  setAttribute(key, value) { this[key] = value; }
  find(tag) { return this.children.flatMap(child => [...(child.tag === tag ? [child] : []), ...child.find(tag)]); }
}

const window = {};
const document = {
  createElement: tag => new Element(tag),
  createTextNode: text => new Element('text', text),
  createDocumentFragment: () => new Element('fragment'),
};
vm.runInNewContext(source, {document, window, URL});
const render = window.RoundtableMessage.render;
const textOf = el => el.textContent + el.children.map(textOf).join('');

test('message-format.js stays strictly DOM-only with zero innerHTML', () => {
  assert.doesNotMatch(source, /\b(innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval)\b/);
});

test('GFM pipe tables render structured thead/tbody with alignments and inline formatting', () => {
  const md = [
    '下面是两个方案对比：',
    '| 方案 | 成本 | 推荐度 |',
    '| :--- | :---: | ---: |',
    '| **方案 A** | `¥100` | *推荐* |',
    '| 方案 B \\| 备选 | ~~¥300~~ | [文档](https://example.com/b) |',
    '',
    '总结完毕。',
  ].join('\n');
  const tree = render(md);
  const wraps = tree.find('div').filter(el => el.className === 'message-table-wrap');
  assert.equal(wraps.length, 1);
  const table = wraps[0].find('table')[0];
  assert.equal(table.className, 'message-table');
  const ths = table.find('th');
  assert.deepEqual(ths.map(textOf), ['方案', '成本', '推荐度']);
  assert.deepEqual(ths.map(el => el.className), ['align-left', 'align-center', 'align-right']);
  assert.equal(ths.every(el => el.scope === 'col'), true);
  const tbody = table.find('tbody')[0];
  const rows = tbody.find('tr');
  assert.equal(rows.length, 2);
  const row1 = rows[0].find('td');
  assert.equal(row1[0].find('strong')[0].children[0].textContent, '方案 A');
  assert.equal(row1[1].find('code')[0].textContent, '¥100');
  assert.equal(row1[2].find('em')[0].children[0].textContent, '推荐');
  const row2 = rows[1].find('td');
  assert.equal(textOf(row2[0]), '方案 B | 备选');
  assert.equal(row2[1].find('del')[0].children[0].textContent, '¥300');
  assert.equal(row2[2].find('a')[0].href, 'https://example.com/b');
  // Preceding paragraph and trailing paragraph stay intact.
  const paragraphs = tree.find('p').map(textOf);
  assert.deepEqual(paragraphs, ['下面是两个方案对比：', '总结完毕。']);
});

test('tables neutralize HTML/XSS payloads and tolerate uneven row column counts', () => {
  const md = [
    '| 项 | 值 |',
    '| --- | --- |',
    '| <script>alert(1)</script> | [点我](javascript:alert(1)) | 多余列 |',
    '| 只有一列 |',
  ].join('\n');
  const tree = render(md);
  assert.equal(tree.find('script').length, 0);
  assert.equal(tree.find('a').length, 0);
  const rows = tree.find('tbody')[0].find('tr');
  assert.equal(rows[0].find('td').length, 2);
  assert.equal(textOf(rows[0].find('td')[0]), '<script>alert(1)</script>');
  assert.equal(rows[1].find('td').length, 2);
  assert.equal(textOf(rows[1].find('td')[1]), '');
  const warning = tree.find('details').find(row=>row.className==='table-mismatch');
  assert.equal(warning.open, true);
  assert.match(textOf(warning), /第 1 行原文\n.*多余列/);
  assert.doesNotMatch(textOf(warning), /第 2 行/);
});

test("empty padding and escaped separators don't make an otherwise regular grid ambiguous", () => {
  const tree = render("| 标题 | 数量 |\n|---|---|\n| A\\|B | 3 ||\n| C |");
  assert.equal(tree.find("details").length, 0);
  assert.equal(textOf(tree.find("td")[0]), "A|B");
});

test('inline italic, bold-italic, and strikethrough avoid breaking math or snake_case', () => {
  const md = '计算 3 * 4 * 5，保留 foo_bar_baz，支持 *斜体*、***粗斜体***、*带 **加粗** 斜体* 和 ~~删除线~~。';
  const tree = render(md);
  assert.equal(tree.find('em').map(textOf).join('|'), '斜体|粗斜体|带 加粗 斜体');
  assert.equal(tree.find('del').map(textOf).join('|'), '删除线');
  assert.ok(textOf(tree).includes('3 * 4 * 5'));
  assert.ok(textOf(tree).includes('foo_bar_baz'));
});

test('horizontal rules are never misclassified as tables', () => {
  const tree = render('上一段\n\n---\n\n下一段');
  assert.equal(tree.find('table').length, 0);
  assert.equal(tree.find('hr').length, 1);
});
