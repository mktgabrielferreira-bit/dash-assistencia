import fs from "node:fs/promises";
import path from "node:path";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const [workDir, source, manifestFile, output] = process.argv.slice(2);
const require = createRequire(path.join(workDir, "runner.cjs"));
const { FileBlob, SpreadsheetFile, Workbook } = await import(
  pathToFileURL(require.resolve("@oai/artifact-tool")).href
);

async function renderHeaders(workbook, names, prefix) {
  for (const name of names) {
    const image = await workbook.render({ sheetName: name, range: "A1:F3", scale: 1, format: "png" });
    await fs.writeFile(path.join(workDir, `${prefix}-${name}.png`), new Uint8Array(await image.arrayBuffer()));
  }
}

if (!output) {
  const original = await SpreadsheetFile.importXlsx(await FileBlob.load(source));
  await renderHeaders(original, ["instalacoes", "atendimentos", "agendamentos_nextqs", "tiflux-ticket", "tiflux-chat"], "original");
} else {
  const manifest = JSON.parse(await fs.readFile(manifestFile, "utf8"));
  const workbook = Workbook.create();
  for (const [name, { headers, rows, formulas, formats }] of Object.entries(manifest)) {
    const sheet = workbook.worksheets.add(name);
    const positions = new Map(headers.map((header, index) => [header, index]));
    const endRow = rows.length + 1;
    const value = (input) => typeof input === "string" && input.startsWith("=") ? "'" + input : input ?? null;
    for (let offset = 0; offset < endRow; offset += 250) {
      const matrix = offset === 0 ? [headers] : [];
      const first = Math.max(0, offset - 1);
      const last = Math.min(rows.length, offset + 249);
      for (const row of rows.slice(first, last)) matrix.push(headers.map((header) => value(row[header])));
      sheet.getRangeByIndexes(offset, 0, matrix.length, headers.length).values = matrix;
    }
    const headerRange = sheet.getRangeByIndexes(0, 0, 1, headers.length);
    headerRange.format = {
      fill: "#233B50",
      font: { color: "#FFFFFF", bold: true, size: 10 },
      rowHeight: 24,
    };
    for (const [index, header] of headers.entries()) {
      const range = sheet.getRangeByIndexes(0, index, 1, 1);
      const lengths = rows.map(row => String(row[header] ?? "").length).sort((a, b) => a - b);
      const ordinaryLength = lengths[Math.floor((lengths.length - 1) * 0.96)] ?? 0;
      const minWidth = { registro_id: 220, origem_registro: 170, unidade: 165, cliente: 190, responsavel: 160 };
      range.format.columnWidthPx = Math.max(
        minWidth[header] ?? 100,
        Math.min(310, 25 + Math.max(ordinaryLength, header.length) * 8),
      );
    }
    sheet.showGridLines = false;
    sheet.freezePanes.freezeRows(1);

    const ranges = new Map();
    for (const [row, column, format] of formats) {
      const key = JSON.stringify([column, format]);
      if (!ranges.has(key)) ranges.set(key, []);
      ranges.get(key).push(row);
    }
    for (const [key, rowNumbers] of ranges) {
      const [column, format] = JSON.parse(key);
      let first = rowNumbers[0];
      let last = first;
      for (const row of [...rowNumbers.slice(1), Infinity]) {
        if (row !== last + 1) {
          sheet.getRangeByIndexes(first - 1, positions.get(column), last - first + 1, 1).setNumberFormat(format);
          first = row;
        }
        last = row;
      }
    }
    for (const [row, column, formula] of formulas) {
      sheet.getCell(row - 1, positions.get(column)).formulas = [[formula]];
    }
  }
  workbook.recalculate();
  const file = await SpreadsheetFile.exportXlsx(workbook);
  await file.save(output);
  await renderHeaders(workbook, Object.keys(manifest), "migrada");
}
