/**
 * What the page shows of an answer of /api/dataset-preview. Plain JavaScript without imports, so that tests/test_dataset_preview.py runs it in Node as it is.
 *
 * @typedef {{ name: string, type: string }} Column
 * @typedef {{ total: number | null, columns: Column[], rows: string[][] }} Preview
 */

/** A value as text, exactly as it came: a small number is not rounded away. @param {unknown} value */
const text = (value) => (value === null || value === undefined ? '' : typeof value === 'object' ? JSON.stringify(value) : String(value));

/** A column is `{name, type}`, or only its name from an older dth. @returns {Column | null} */
function readColumn(column) {
  const { name, type } = typeof column === 'string' ? { name: column, type: '' } : column ?? {};
  return typeof name === 'string' ? { name, type: typeof type === 'string' ? type : '' } : null;
}

/** The preview with every cell as text, or null for an answer that is not one. @param {any} answer @returns {Preview | null} */
export function readPreview(answer) {
  if (!Array.isArray(answer?.columns) || !Array.isArray(answer.rows)) return null;
  const columns = answer.columns.map(readColumn);
  if (columns.includes(null) || !answer.rows.every((row) => row !== null && typeof row === 'object')) return null;
  return {
    total: typeof answer.total === 'number' ? answer.total : null,
    columns,
    rows: answer.rows.map((row) => columns.map(({ name }, i) => text(Array.isArray(row) ? row[i] : row[name]))),
  };
}
