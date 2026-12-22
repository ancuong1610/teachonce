import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { runInNewContext } from 'node:vm';

const workflow = JSON.parse(readFileSync(new URL('../docs/example/n8n-invoice-trial.json', import.meta.url)));
const [manual, gmail, filter, map, excel] = workflow.nodes;
const evaluate = (expression, json) => runInNewContext(`(${expression.slice(3, -2)})`, { $json: json });

const invoice = {
  id: '1234567890123456',
  Subject: 'TeachOnce Trial Invoice INV-0001',
  labels: [{ id: 'Label_1', name: 'teachonce-trial-invoices' }],
  From: 'synthetic@example.test',
  snippet: 'Synthetic body excluded from the spreadsheet',
};

test('trial is a single inactive manual chain with no saved data or credential references', () => {
  assert.equal(workflow.active, false);
  assert.equal(workflow.settings.saveManualExecutions, false);
  for (const setting of ['saveDataErrorExecution', 'saveDataSuccessExecution']) {
    assert.equal(workflow.settings[setting], 'none');
  }
  assert.equal(workflow.settings.saveExecutionProgress, false);
  assert.deepEqual(workflow.pinData, {});
  assert.deepEqual(workflow.nodes.map(node => node.type), [
    'n8n-nodes-base.manualTrigger', 'n8n-nodes-base.gmail', 'n8n-nodes-base.filter',
    'n8n-nodes-base.set', 'n8n-nodes-base.microsoftExcel',
  ]);
  assert.ok(workflow.nodes.every(node => !node.credentials));
  assert.deepEqual(workflow.connections, Object.fromEntries([manual, gmail, filter, map].map((node, i) => [
    node.name, { main: [[{ node: workflow.nodes[i + 1].name, type: 'main', index: 0 }]] },
  ])));
  assert.equal(gmail.parameters.operation, 'getAll');
  assert.equal(gmail.parameters.simple, true);
  assert.equal(gmail.parameters.returnAll, false);
  assert.equal(gmail.parameters.limit, 10);
  assert.equal(gmail.parameters.filters.q, 'label:teachonce-trial-invoices subject:"TeachOnce Trial Invoice"');
  assert.equal(gmail.parameters.filters.includeSpamTrash, false);
  assert.equal(excel.disabled, true);
  assert.equal(excel.parameters.operation, 'upsert');
  assert.equal(excel.parameters.dataMode, 'autoMap');
  assert.equal(excel.parameters.columnToMatchOn, 'message_id');
  assert.equal(excel.parameters.workbook.value, '');
  assert.equal(excel.parameters.worksheet.value, '');
});

test('only the exact labeled synthetic invoice shape reaches Excel', () => {
  const condition = filter.parameters.conditions.conditions[0];
  assert.deepEqual(condition.operator, { type: 'boolean', operation: 'true', singleValue: true });
  assert.equal(evaluate(condition.leftValue, invoice), true);
  for (const input of [
    {},
    { ...invoice, labels: [] },
    { ...invoice, labels: [{ name: 'invoices' }] },
    { ...invoice, Subject: 'TeachOnce Trial Invoice INV-0001 extra' },
    { ...invoice, Subject: 'TeachOnce Trial Invoice INV-0001\n' },
    { ...invoice, Subject: '=HYPERLINK("https://example.test")' },
    { ...invoice, id: '=1+1' },
    { ...invoice, id: 12345 },
  ]) assert.equal(evaluate(condition.leftValue, input), false);
});

test('the row has only two safe fields and a stable, lossless message key', () => {
  assert.equal(map.parameters.includeOtherFields, false);
  const row = input => Object.fromEntries(map.parameters.assignments.assignments.map(({ name, value }) => [
    name, evaluate(value, input),
  ]));
  assert.deepEqual(row(invoice), { message_id: 'gmail:1234567890123456', invoice_ref: 'INV-0001' });
  assert.equal(row({ ...invoice, Subject: 'TeachOnce Trial Invoice INV-0002' }).message_id, row(invoice).message_id);
});
