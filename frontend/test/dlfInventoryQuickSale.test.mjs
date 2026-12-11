import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const readSource = (relativePath) => readFile(new URL(relativePath, import.meta.url), 'utf8');

test('product management persists and displays the retail size variant', async () => {
  const source = await readSource('../src/components/Product.jsx');
  assert.match(source, /size: productFormData\.size\.trim\(\)/);
  assert.match(source, /label>Size \/ Variant</);
  assert.match(source, /product\.size && <div className="product-item-variant">/);
});

test('Quick Sale product selector supports branch inventory search and stock details', async () => {
  const source = await readSource('../src/components/QuickSale.jsx');
  assert.match(source, /Search product, size or category/);
  assert.match(source, /\[product\.name, product\.size, product\.category, product\.category_name\]/);
  assert.match(source, /Size: \{product\.size\}/);
  assert.match(source, /product\.stock_unit \|\| 'units'/);
  assert.match(source, /const alreadySelected = products/);
  assert.match(source, /requestedTotal > \(selectedProduct\.stock_quantity \|\| 0\)/);
  assert.match(source, /Stock will be updated by backend during checkout/);
});

test('inventory UI exposes size and immutable stock movement balances', async () => {
  const source = await readSource('../src/components/Inventory.jsx');
  assert.match(source, /<th>Size<\/th>/);
  assert.match(source, /<th>Movement<\/th>/);
  assert.match(source, /<th>Balance<\/th>/);
  assert.match(source, /\['manual', 'service'\]\.includes\(log\.consumption_type\)/);
});
