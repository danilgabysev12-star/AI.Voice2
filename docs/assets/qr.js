/* AI.Voice — tiny offline QR encoder (byte mode, error correction L, v1..v10).
 *
 * The cabinet must show a QR code without any external request (CSP allows only
 * 'self' and data:), so the encoder is bundled here.  It follows ISO/IEC 18004:
 * finder/timing/alignment patterns, Reed–Solomon ECC over GF(256), all eight
 * masks and the standard penalty score.
 *
 *   AIQR.toCanvas(canvas, 'https://aivoice-api.onrender.com/phone?num=...');
 *   AIQR.toDataURL(text, { scale: 6, margin: 4 }) // PNG data: URL
 */
(function (global) {
  'use strict';

  // Error correction level L: format bits = 1.  Versions 1..10 are plenty for
  // a /phone URL (~55 bytes) and keep the file small.
  var EC_FORMAT_BITS = 1;
  var SPEC = {
    1: { ec: 7, groups: [[1, 19]] },
    2: { ec: 10, groups: [[1, 34]] },
    3: { ec: 15, groups: [[1, 55]] },
    4: { ec: 20, groups: [[1, 80]] },
    5: { ec: 26, groups: [[1, 108]] },
    6: { ec: 18, groups: [[2, 68]] },
    7: { ec: 20, groups: [[2, 78]] },
    8: { ec: 24, groups: [[2, 97]] },
    9: { ec: 30, groups: [[2, 116]] },
    10: { ec: 18, groups: [[2, 68], [2, 69]] }
  };
  var ALIGN = {
    1: [],
    2: [6, 18],
    3: [6, 22],
    4: [6, 26],
    5: [6, 30],
    6: [6, 34],
    7: [6, 22, 38],
    8: [6, 24, 42],
    9: [6, 26, 46],
    10: [6, 28, 50]
  };

  var EXP = new Uint8Array(512);
  var LOG = new Uint8Array(256);
  (function initGalois() {
    var x = 1;
    for (var i = 0; i < 255; i += 1) {
      EXP[i] = x;
      LOG[x] = i;
      x <<= 1;
      if (x & 0x100) x ^= 0x11d;
    }
    for (var j = 255; j < 512; j += 1) EXP[j] = EXP[j - 255];
  })();

  function gfMul(a, b) {
    if (!a || !b) return 0;
    return EXP[LOG[a] + LOG[b]];
  }

  function rsPoly(degree) {
    // Generator polynomial ∏(x - α^i), coefficients ascending (poly[degree] = 1).
    var poly = [1];
    for (var i = 0; i < degree; i += 1) {
      var next = new Array(poly.length + 1).fill(0);
      for (var j = 0; j < poly.length; j += 1) {
        next[j] ^= gfMul(poly[j], EXP[i]);
        next[j + 1] ^= poly[j];
      }
      poly = next;
    }
    return poly.reverse(); // descending, poly[0] = 1
  }

  function rsEncode(data, ecLen) {
    var gen = rsPoly(ecLen);
    var buf = data.concat(new Array(ecLen).fill(0));
    for (var i = 0; i < data.length; i += 1) {
      var factor = buf[i];
      if (!factor) continue;
      for (var j = 0; j < gen.length; j += 1) {
        buf[i + j] ^= gfMul(gen[j], factor);
      }
    }
    return buf.slice(data.length);
  }

  function utf8Bytes(text) {
    if (typeof TextEncoder !== 'undefined') return Array.from(new TextEncoder().encode(text));
    var out = [];
    var encoded = unescape(encodeURIComponent(text));
    for (var i = 0; i < encoded.length; i += 1) out.push(encoded.charCodeAt(i) & 0xff);
    return out;
  }

  function dataCapacity(version) {
    var spec = SPEC[version];
    var total = 0;
    spec.groups.forEach(function (group) { total += group[0] * group[1]; });
    return total;
  }

  function charCountBits(version) {
    return version < 10 ? 8 : 16;
  }

  function pickVersion(byteLength) {
    for (var version = 1; version <= 10; version += 1) {
      var bits = 4 + charCountBits(version) + byteLength * 8;
      if (bits <= dataCapacity(version) * 8) return version;
    }
    throw new Error('QR: текст слишком длинный для версии 10-L');
  }

  function buildCodewords(bytes, version) {
    var capacity = dataCapacity(version);
    var bits = [];
    function push(value, length) {
      for (var i = length - 1; i >= 0; i -= 1) bits.push((value >>> i) & 1);
    }
    push(4, 4); // byte mode
    push(bytes.length, charCountBits(version));
    bytes.forEach(function (byte) { push(byte, 8); });

    var capacityBits = capacity * 8;
    if (bits.length > capacityBits) throw new Error('QR: переполнение данных');
    var terminator = Math.min(4, capacityBits - bits.length);
    for (var t = 0; t < terminator; t += 1) bits.push(0);
    while (bits.length % 8 !== 0) bits.push(0);

    var words = [];
    for (var i = 0; i < bits.length; i += 8) {
      var value = 0;
      for (var j = 0; j < 8; j += 1) value = (value << 1) | bits[i + j];
      words.push(value);
    }
    var pad = 0;
    while (words.length < capacity) {
      words.push(pad % 2 === 0 ? 0xec : 0x11);
      pad += 1;
    }
    return words;
  }

  function interleave(words, version) {
    var spec = SPEC[version];
    var dataBlocks = [];
    var ecBlocks = [];
    var offset = 0;
    spec.groups.forEach(function (group) {
      for (var b = 0; b < group[0]; b += 1) {
        var block = words.slice(offset, offset + group[1]);
        offset += group[1];
        dataBlocks.push(block);
        ecBlocks.push(rsEncode(block, spec.ec));
      }
    });

    var out = [];
    var maxData = 0;
    dataBlocks.forEach(function (block) { maxData = Math.max(maxData, block.length); });
    for (var i = 0; i < maxData; i += 1) {
      dataBlocks.forEach(function (block) { if (i < block.length) out.push(block[i]); });
    }
    for (var j = 0; j < spec.ec; j += 1) {
      ecBlocks.forEach(function (block) { out.push(block[j]); });
    }
    return out;
  }

  function createMatrix(version) {
    var size = version * 4 + 17;
    var modules = [];
    var reserved = [];
    for (var y = 0; y < size; y += 1) {
      modules.push(new Array(size).fill(false));
      reserved.push(new Array(size).fill(false));
    }

    function setFn(x, y, dark) {
      if (x < 0 || y < 0 || x >= size || y >= size) return;
      modules[y][x] = Boolean(dark);
      reserved[y][x] = true;
    }

    function drawFinder(cx, cy) {
      for (var dy = -4; dy <= 4; dy += 1) {
        for (var dx = -4; dx <= 4; dx += 1) {
          var dist = Math.max(Math.abs(dx), Math.abs(dy));
          setFn(cx + dx, cy + dy, dist !== 2 && dist !== 4);
        }
      }
    }

    // Timing patterns first: the finders overwrite their corners afterwards.
    for (var i = 0; i < size; i += 1) {
      setFn(6, i, i % 2 === 0);
      setFn(i, 6, i % 2 === 0);
    }

    drawFinder(3, 3);
    drawFinder(size - 4, 3);
    drawFinder(3, size - 4);

    var centers = ALIGN[version];
    for (var a = 0; a < centers.length; a += 1) {
      for (var b = 0; b < centers.length; b += 1) {
        var overlaps = (a === 0 && b === 0)
          || (a === 0 && b === centers.length - 1)
          || (a === centers.length - 1 && b === 0);
        if (overlaps) continue;
        var cx = centers[b];
        var cy = centers[a];
        for (var dy2 = -2; dy2 <= 2; dy2 += 1) {
          for (var dx2 = -2; dx2 <= 2; dx2 += 1) {
            setFn(cx + dx2, cy + dy2, Math.max(Math.abs(dx2), Math.abs(dy2)) !== 1);
          }
        }
      }
    }

    // Reserve every format-info cell (two copies + the always-dark module).
    var formatCells = [];
    for (var k = 0; k <= 5; k += 1) formatCells.push([8, k]);
    formatCells.push([8, 7], [8, 8], [7, 8]);
    for (var m = 9; m < 15; m += 1) formatCells.push([14 - m, 8]);
    for (var n = 0; n < 8; n += 1) formatCells.push([size - 1 - n, 8]);
    for (var p = 8; p < 15; p += 1) formatCells.push([8, size - 15 + p]);
    formatCells.push([8, size - 8]);
    formatCells.forEach(function (cell) { setFn(cell[0], cell[1], false); });

    // Version information for v7+ (both 6x3 blocks).
    if (version >= 7) {
      var rem = version;
      for (var r = 0; r < 12; r += 1) rem = (rem << 1) ^ ((rem >>> 11) * 0x1f25);
      var vbits = (version << 12) | rem;
      for (var q = 0; q < 18; q += 1) {
        var bit = ((vbits >>> q) & 1) !== 0;
        var aa = size - 11 + (q % 3);
        var bb = Math.floor(q / 3);
        setFn(aa, bb, bit);
        setFn(bb, aa, bit);
      }
    }

    return { size: size, modules: modules, reserved: reserved };
  }

  function placeData(matrix, codewords) {
    var size = matrix.size;
    var modules = matrix.modules;
    var reserved = matrix.reserved;
    var bitIndex = 0;
    var totalBits = codewords.length * 8;

    function bitAt(index) {
      return ((codewords[index >>> 3] >>> (7 - (index & 7))) & 1) !== 0;
    }

    for (var right = size - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5;
      for (var vert = 0; vert < size; vert += 1) {
        for (var j = 0; j < 2; j += 1) {
          var x = right - j;
          var upward = ((right + 1) & 2) === 0;
          var y = upward ? size - 1 - vert : vert;
          if (reserved[y][x]) continue;
          modules[y][x] = bitIndex < totalBits ? bitAt(bitIndex) : false;
          bitIndex += 1;
        }
      }
    }
  }

  function maskBit(mask, x, y) {
    switch (mask) {
      case 0: return (x + y) % 2 === 0;
      case 1: return y % 2 === 0;
      case 2: return x % 3 === 0;
      case 3: return (x + y) % 3 === 0;
      case 4: return (Math.floor(x / 3) + Math.floor(y / 2)) % 2 === 0;
      case 5: return ((x * y) % 2) + ((x * y) % 3) === 0;
      case 6: return (((x * y) % 2) + ((x * y) % 3)) % 2 === 0;
      case 7: return (((x + y) % 2) + ((x * y) % 3)) % 2 === 0;
      default: return false;
    }
  }

  function drawFormatBits(matrix, mask) {
    var size = matrix.size;
    var modules = matrix.modules;
    function put(x, y, dark) { modules[y][x] = dark; }

    var data = (EC_FORMAT_BITS << 3) | mask;
    var rem = data;
    for (var i = 0; i < 10; i += 1) rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
    var bits = ((data << 10) | rem) ^ 0x5412;
    function bit(index) { return ((bits >>> index) & 1) !== 0; }

    for (var a = 0; a <= 5; a += 1) put(8, a, bit(a));
    put(8, 7, bit(6));
    put(8, 8, bit(7));
    put(7, 8, bit(8));
    for (var b = 9; b < 15; b += 1) put(14 - b, 8, bit(b));

    for (var c = 0; c < 8; c += 1) put(size - 1 - c, 8, bit(c));
    for (var d = 8; d < 15; d += 1) put(8, size - 15 + d, bit(d));
    put(8, size - 8, true);
  }

  function cloneMatrix(matrix) {
    return matrix.modules.map(function (row) { return row.slice(); });
  }

  function applyMask(matrix, mask) {
    var size = matrix.size;
    var modules = matrix.modules;
    var reserved = matrix.reserved;
    for (var y = 0; y < size; y += 1) {
      for (var x = 0; x < size; x += 1) {
        if (!reserved[y][x] && maskBit(mask, x, y)) modules[y][x] = !modules[y][x];
      }
    }
  }

  function penalty(modules, size) {
    var score = 0;
    var x;
    var y;
    var run;
    var dark = 0;

    // Rule 1: runs of five or more identical modules.
    for (y = 0; y < size; y += 1) {
      run = 1;
      for (x = 1; x < size; x += 1) {
        if (modules[y][x] === modules[y][x - 1]) {
          run += 1;
        } else {
          if (run >= 5) score += 3 + (run - 5);
          run = 1;
        }
      }
      if (run >= 5) score += 3 + (run - 5);
    }
    for (x = 0; x < size; x += 1) {
      run = 1;
      for (y = 1; y < size; y += 1) {
        if (modules[y][x] === modules[y - 1][x]) {
          run += 1;
        } else {
          if (run >= 5) score += 3 + (run - 5);
          run = 1;
        }
      }
      if (run >= 5) score += 3 + (run - 5);
    }

    // Rule 2: 2x2 blocks of one colour.
    for (y = 0; y < size - 1; y += 1) {
      for (x = 0; x < size - 1; x += 1) {
        var c = modules[y][x];
        if (c === modules[y][x + 1] && c === modules[y + 1][x] && c === modules[y + 1][x + 1]) {
          score += 3;
        }
      }
    }

    // Rule 3: finder-like 1:1:3:1:1 patterns with four light modules.
    var patternA = [true, false, true, true, true, false, true, false, false, false, false];
    var patternB = [false, false, false, false, true, false, true, true, true, false, true];
    function matches(get, start) {
      var okA = true;
      var okB = true;
      for (var i = 0; i < 11; i += 1) {
        var value = get(start + i);
        if (value !== patternA[i]) okA = false;
        if (value !== patternB[i]) okB = false;
        if (!okA && !okB) return false;
      }
      return true;
    }
    for (y = 0; y < size; y += 1) {
      for (x = 0; x <= size - 11; x += 1) {
        if (matches(function (i) { return modules[y][i]; }, x)) score += 40;
      }
    }
    for (x = 0; x < size; x += 1) {
      for (y = 0; y <= size - 11; y += 1) {
        if (matches(function (i) { return modules[i][x]; }, y)) score += 40;
      }
    }

    // Rule 4: deviation from a 50% dark ratio.
    for (y = 0; y < size; y += 1) {
      for (x = 0; x < size; x += 1) if (modules[y][x]) dark += 1;
    }
    var total = size * size;
    var k = Math.floor(Math.abs(dark * 20 - total * 10) / total);
    score += k * 10;
    return score;
  }

  function encode(text) {
    var bytes = utf8Bytes(String(text == null ? '' : text));
    if (!bytes.length) throw new Error('QR: пустой текст');
    var version = pickVersion(bytes.length);
    var codewords = interleave(buildCodewords(bytes, version), version);

    var base = createMatrix(version);
    placeData(base, codewords);

    var best = null;
    for (var mask = 0; mask < 8; mask += 1) {
      var modules = cloneMatrix(base);
      var candidate = { size: base.size, modules: modules, reserved: base.reserved };
      applyMask(candidate, mask);
      drawFormatBits(candidate, mask);
      var score = penalty(modules, base.size);
      if (!best || score < best.score) best = { size: base.size, modules: modules, mask: mask, score: score };
    }
    return { size: best.size, modules: best.modules, mask: best.mask, version: version };
  }

  function toCanvas(canvas, text, options) {
    var opts = options || {};
    var margin = opts.margin == null ? 4 : Math.max(0, Number(opts.margin) || 0);
    var qr = encode(text);
    var scale = opts.scale || 4;
    var pixelSize = Math.max(80, Number(opts.size) || 240);
    scale = Math.max(1, Math.floor(pixelSize / (qr.size + margin * 2)));
    var total = (qr.size + margin * 2) * scale;
    canvas.width = total;
    canvas.height = total;
    if (opts.pixelated) canvas.style.imageRendering = 'pixelated';
    var ctx = canvas.getContext('2d');
    ctx.fillStyle = opts.background || '#ffffff';
    ctx.fillRect(0, 0, total, total);
    ctx.fillStyle = opts.color || '#080a0f';
    for (var y = 0; y < qr.size; y += 1) {
      for (var x = 0; x < qr.size; x += 1) {
        if (qr.modules[y][x]) {
          ctx.fillRect((x + margin) * scale, (y + margin) * scale, scale, scale);
        }
      }
    }
    return qr;
  }

  function toDataURL(text, options) {
    var canvas = document.createElement('canvas');
    toCanvas(canvas, text, options || {});
    return canvas.toDataURL('image/png');
  }

  global.AIQR = {
    encode: encode,
    toCanvas: toCanvas,
    toDataURL: toDataURL,
    // Exposed for the offline self-test only; not part of the public surface.
    _internal: {
      buildCodewords: buildCodewords,
      interleave: interleave,
      rsEncode: rsEncode,
      rsPoly: rsPoly,
      pickVersion: pickVersion
    }
  };
})(window);
