'use strict';

// Minimal, dependency-free Electron ASAR reader/repacker.
// The repacker only copies existing entries and replaces selected files; it
// keeps unpacked/link entries untouched.

const fs = require('fs');

function readArchiveHeader(archive) {
  const fd = fs.openSync(archive, 'r');
  try {
    const head = Buffer.alloc(16);
    if (fs.readSync(fd, head, 0, 16, 0) !== 16) throw new Error('asar: short header');
    const sizePicklePayload = head.readUInt32LE(0);
    const headerSize = head.readUInt32LE(4);
    const headerPicklePayload = head.readUInt32LE(8);
    const jsonLength = head.readUInt32LE(12);
    if (sizePicklePayload !== 4) throw new Error('asar: unexpected size pickle');
    if (headerSize < 8 || headerPicklePayload !== headerSize - 4) throw new Error('asar: inconsistent header size');
    if (jsonLength === 0 || jsonLength > headerSize - 8) throw new Error('asar: bad JSON length');
    const json = Buffer.alloc(jsonLength);
    if (fs.readSync(fd, json, 0, jsonLength, 16) !== jsonLength) throw new Error('asar: short JSON header');
    return { fd, header: JSON.parse(json.toString('utf8')), headerSize, dataBase: 8 + headerSize };
  } catch (error) {
    fs.closeSync(fd);
    throw error;
  }
}

function listFileEntries(header) {
  const entries = [];
  (function walk(files, prefix) {
    for (const [name, node] of Object.entries(files || {})) {
      const p = prefix ? `${prefix}/${name}` : name;
      if (node.files) walk(node.files, p);
      else entries.push({ path: p, node });
    }
  })(header.files, '');
  return entries;
}

function readFileFromArchive(archivePath, relativePath) {
  const archive = readArchiveHeader(archivePath);
  try {
    const entry = listFileEntries(archive.header).find((item) => item.path === relativePath);
    if (!entry || entry.node.unpacked || entry.node.link) {
      throw new Error(`asar: cannot read archived file ${relativePath}`);
    }
    const size = Number(entry.node.size);
    const data = Buffer.alloc(size);
    const position = archive.dataBase + Number(entry.node.offset);
    if (size > 0 && fs.readSync(archive.fd, data, 0, size, position) !== size) {
      throw new Error(`asar: short read for ${relativePath}`);
    }
    return data;
  } finally {
    fs.closeSync(archive.fd);
  }
}

function repackAsar(archivePath, replacements, outPath) {
  const archive = readArchiveHeader(archivePath);
  const outFd = fs.openSync(outPath, 'w+');
  try {
    const plans = [];
    const entries = listFileEntries(archive.header);
    let dataOffset = 0;
    let hadIntegrity = false;

    for (const { path, node } of entries) {
      if (Object.prototype.hasOwnProperty.call(node, 'integrity')) {
        hadIntegrity = true;
        delete node.integrity;
      }
      if (node.unpacked || node.link) continue;

      const originalOffset = Number(node.offset);
      const originalSize = Number(node.size);
      if (!Number.isSafeInteger(originalOffset) || !Number.isSafeInteger(originalSize)) {
        throw new Error(`asar: invalid offset/size for ${path}`);
      }
      const replacement = Object.prototype.hasOwnProperty.call(replacements, path)
        ? (Buffer.isBuffer(replacements[path]) ? replacements[path] : Buffer.from(replacements[path]))
        : null;
      const newSize = replacement ? replacement.length : originalSize;
      node.size = newSize;
      node.offset = String(dataOffset);
      plans.push({ replacement, originalOffset, originalSize, newOffset: dataOffset, newSize });
      dataOffset += newSize;
    }

    const rawJson = Buffer.from(JSON.stringify(archive.header), 'utf8');
    const padding = Buffer.alloc((4 - (rawJson.length % 4)) % 4);
    const paddedJson = Buffer.concat([rawJson, padding]);
    const headerBuf = Buffer.alloc(8 + paddedJson.length);
    headerBuf.writeUInt32LE(4 + paddedJson.length, 0);
    headerBuf.writeUInt32LE(rawJson.length, 4);
    paddedJson.copy(headerBuf, 8);

    const prefix = Buffer.alloc(8);
    prefix.writeUInt32LE(4, 0);
    prefix.writeUInt32LE(headerBuf.length, 4);

    fs.writeSync(outFd, prefix, 0, 8, 0);
    fs.writeSync(outFd, headerBuf, 0, headerBuf.length, 8);

    const dataStart = 8 + headerBuf.length;
    const copyBuf = Buffer.allocUnsafe(1024 * 1024);
    for (const plan of plans) {
      let outPos = dataStart + plan.newOffset;
      if (plan.replacement) {
        if (plan.replacement.length > 0) {
          fs.writeSync(outFd, plan.replacement, 0, plan.replacement.length, outPos);
        }
        continue;
      }
      let remaining = plan.originalSize;
      let inPos = archive.dataBase + plan.originalOffset;
      while (remaining > 0) {
        const chunk = Math.min(copyBuf.length, remaining);
        const read = fs.readSync(archive.fd, copyBuf, 0, chunk, inPos);
        if (read <= 0) throw new Error('asar: unexpected end of input archive');
        fs.writeSync(outFd, copyBuf, 0, read, outPos);
        inPos += read;
        outPos += read;
        remaining -= read;
      }
    }

    const totalBytes = dataStart + dataOffset;
    fs.ftruncateSync(outFd, totalBytes);
    fs.fsyncSync(outFd);
    return { bytes: totalBytes, files: plans.length, hadIntegrity };
  } finally {
    fs.closeSync(outFd);
    fs.closeSync(archive.fd);
  }
}

module.exports = { readArchiveHeader, listFileEntries, readFileFromArchive, repackAsar };
