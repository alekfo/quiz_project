// QR Model 2, version 6-L, byte mode and mask 0. No external service is used.
(() => {
    'use strict';

    const size = 41;
    const dataPerBlock = 68;
    const paritySize = 18;

    function multiply(a, b) {
        let value = 0;
        while (b) {
            if (b & 1) value ^= a;
            a = (a << 1) ^ ((a & 128) ? 0x11d : 0);
            b >>>= 1;
        }
        return value;
    }

    function parity(data) {
        let polynomial = [1];
        let root = 1;
        for (let i = 0; i < paritySize; i++) {
            const next = Array(polynomial.length + 1).fill(0);
            polynomial.forEach((value, j) => {
                next[j] ^= value;
                next[j + 1] ^= multiply(value, root);
            });
            polynomial = next;
            root = multiply(root, 2);
        }
        const remainder = [...data, ...Array(paritySize).fill(0)];
        for (let i = 0; i < data.length; i++) {
            const factor = remainder[i];
            polynomial.forEach((value, j) => {
                remainder[i + j] ^= multiply(value, factor);
            });
        }
        return remainder.slice(data.length);
    }

    function codewords(bytes) {
        const bits = [];
        function append(value, width) {
            for (let i = width - 1; i >= 0; i--) bits.push((value >>> i) & 1);
        }
        append(4, 4);
        append(bytes.length, 8);
        bytes.forEach(value => append(value, 8));
        append(0, 4);
        while (bits.length % 8) bits.push(0);
        const data = [];
        for (let i = 0; i < bits.length; i += 8) {
            data.push(bits.slice(i, i + 8).reduce((value, bit) => (value << 1) | bit, 0));
        }
        for (let pad = 0; data.length < dataPerBlock * 2; pad++) {
            data.push(pad % 2 ? 0x11 : 0xec);
        }
        const first = data.slice(0, dataPerBlock);
        const second = data.slice(dataPerBlock);
        const interleave = (a, b) => a.flatMap((value, i) => [value, b[i]]);
        return [...interleave(first, second), ...interleave(parity(first), parity(second))];
    }

    function matrix(bytes) {
        const modules = Array.from({length: size}, () => Array(size).fill(null));
        function set(x, y, black) {
            if (x >= 0 && y >= 0 && x < size && y < size) modules[y][x] = black;
        }
        for (let i = 0; i < size; i++) {
            set(6, i, i % 2 === 0);
            set(i, 6, i % 2 === 0);
        }
        for (const [cx, cy] of [[3, 3], [size - 4, 3], [3, size - 4]]) {
            for (let y = -4; y <= 4; y++) {
                for (let x = -4; x <= 4; x++) {
                    const distance = Math.max(Math.abs(x), Math.abs(y));
                    set(cx + x, cy + y, distance !== 2 && distance !== 4);
                }
            }
        }
        for (let y = -2; y <= 2; y++) {
            for (let x = -2; x <= 2; x++) {
                set(34 + x, 34 + y, Math.max(Math.abs(x), Math.abs(y)) !== 1);
            }
        }
        const format = 0x77c4;
        const formatBit = i => Boolean((format >>> i) & 1);
        for (let i = 0; i < 6; i++) set(8, i, formatBit(i));
        set(8, 7, formatBit(6));
        set(8, 8, formatBit(7));
        set(7, 8, formatBit(8));
        for (let i = 9; i < 15; i++) set(14 - i, 8, formatBit(i));
        for (let i = 0; i < 8; i++) set(size - 1 - i, 8, formatBit(i));
        for (let i = 8; i < 15; i++) set(8, size - 15 + i, formatBit(i));
        set(8, size - 8, true);

        const words = codewords(bytes);
        let bit = 0;
        let upwards = true;
        for (let right = size - 1; right > 0; right -= 2) {
            if (right === 6) right--;
            for (let offset = 0; offset < size; offset++) {
                const y = upwards ? size - 1 - offset : offset;
                for (const x of [right, right - 1]) {
                    if (modules[y][x] !== null) continue;
                    const value = (words[bit >>> 3] >>> (7 - (bit & 7))) & 1;
                    set(x, y, Boolean(value ^ ((x + y) % 2 === 0)));
                    bit++;
                }
            }
            upwards = !upwards;
        }
        return modules;
    }

    window.drawQuickplayQr = (canvas, url) => {
        const bytes = new TextEncoder().encode(url);
        if (bytes.length > dataPerBlock * 2 - 2) return false;
        const context = canvas.getContext('2d');
        if (!context) return false;
        const scale = 6;
        const margin = 4;
        canvas.width = canvas.height = (size + margin * 2) * scale;
        context.fillStyle = '#fff';
        context.fillRect(0, 0, canvas.width, canvas.height);
        context.fillStyle = '#000';
        matrix(bytes).forEach((row, y) => row.forEach((black, x) => {
            if (black) context.fillRect((x + margin) * scale, (y + margin) * scale, scale, scale);
        }));
        return true;
    };
})();
