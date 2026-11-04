// This exports reference material only. It never imports sample articles into a database.
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const input = process.argv[2];
if (!input) throw new Error('Usage: node scripts/export-reference-samples.cjs /path/to/prototype/index.html');
const html = fs.readFileSync(input, 'utf8');
const source = html.slice(html.indexOf('const CATEGORIES ='), html.indexOf('/* 今日摘要的期次信息'));
const context = {};
vm.runInNewContext(source + '\nresult = { articles: ARTICLES, categories: CATEGORIES };', context, { timeout: 1000 });
const samples = context.result.articles.map(article => {
  const references = [];
  function blocks(section, key) {
    return section.blocks.map((block, index) => {
      const result = { type: 'paragraph', text: '', items: [], headers: [], rows: [], evidence_ids: [] };
      if (block.p) {
        result.text = block.p.filter(x => typeof x === 'string').join('');
        block.p.filter(x => typeof x === 'object').forEach(x => references.push({ section: key, block_index: index, source_id: x.cite }));
      }
      if (block.ul) {
        result.type = 'list'; result.items = block.ul.map(x => x.strong + x.text);
        block.ul.filter(x => x.cite).forEach(x => references.push({ section: key, block_index: index, source_id: x.cite.cite }));
      }
      if (block.table) { result.type = 'table'; result.headers = block.table.head; result.rows = block.table.rows; }
      return result;
    });
  }
  return { reference_id: article.id, use: 'reference_only_not_publishable', content: {
    title: article.title, category: article.category, publisher: article.publisher, source_date: article.date,
    basis: article.basis, summary: article.summary,
    reading: { lead: article.reading.lead, blocks: blocks(article.reading, 'reading') },
    insight: { lead: article.insight.lead, blocks: blocks(article.insight, 'insight') },
  }, reference_sources: article.sources, reference_positions: references };
});
const root = path.resolve(__dirname, '..');
fs.writeFileSync(path.join(root, 'configs/article-reference-samples.json'), JSON.stringify(samples, null, 2) + '\n');
fs.writeFileSync(path.join(root, 'configs/categories.json'), JSON.stringify(context.result.categories.map(({ key, name }) => ({ key, name })), null, 2) + '\n');
console.log('Exported three reference samples and six categories; no production records created.');
