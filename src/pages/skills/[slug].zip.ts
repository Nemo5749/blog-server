import { deflateRawSync } from 'node:zlib';
import type { APIRoute, GetStaticPaths } from 'astro';
import { getSortedSkills, type EnrichedSkill } from '../../lib/skills';

const CRC_TABLE = new Uint32Array(256);
for (let i = 0; i < 256; i++) {
    let c = i;
    for (let k = 0; k < 8; k++) {
        c = (c & 1) !== 0 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    }
    CRC_TABLE[i] = c >>> 0;
}

function crc32(buf: Uint8Array): number {
    let crc = 0xffffffff;
    for (let i = 0; i < buf.length; i++) {
        crc = CRC_TABLE[(crc ^ buf[i]) & 0xff] ^ (crc >>> 8);
    }
    return (crc ^ 0xffffffff) >>> 0;
}

interface ZipEntryInput {
    name: string;
    data: Buffer;
    executable?: boolean;
}

function buildZip(entries: ZipEntryInput[]): Buffer {
    const localParts: Buffer[] = [];
    const centralParts: Buffer[] = [];
    let offset = 0;

    // Deterministic DOS timestamp (2026-12-18 00:00:00) for reproducible builds.
    const dosTime = 0;
    const dosDate = ((2026 - 1980) << 9) | (12 << 5) | 18;

    for (const entry of entries) {
        const nameBuf = Buffer.from(entry.name, 'utf8');
        const raw = entry.data;
        const compressed = deflateRawSync(raw, { level: 9 });
        const crc = crc32(raw);
        const flags = 0x0800; // UTF-8 filename flag
        const method = 8; // Deflate

        const localHeader = Buffer.alloc(30);
        localHeader.writeUInt32LE(0x04034b50, 0);
        localHeader.writeUInt16LE(20, 4);
        localHeader.writeUInt16LE(flags, 6);
        localHeader.writeUInt16LE(method, 8);
        localHeader.writeUInt16LE(dosTime, 10);
        localHeader.writeUInt16LE(dosDate, 12);
        localHeader.writeUInt32LE(crc, 14);
        localHeader.writeUInt32LE(compressed.length, 18);
        localHeader.writeUInt32LE(raw.length, 22);
        localHeader.writeUInt16LE(nameBuf.length, 26);
        localHeader.writeUInt16LE(0, 28);

        localParts.push(localHeader, nameBuf, compressed);

        const unixMode = entry.executable ? 0o100755 : 0o100644;
        const centralHeader = Buffer.alloc(46);
        centralHeader.writeUInt32LE(0x02014b50, 0);
        centralHeader.writeUInt16LE((3 << 8) | 20, 4); // Unix + PKZIP 2.0
        centralHeader.writeUInt16LE(20, 6);
        centralHeader.writeUInt16LE(flags, 8);
        centralHeader.writeUInt16LE(method, 10);
        centralHeader.writeUInt16LE(dosTime, 12);
        centralHeader.writeUInt16LE(dosDate, 14);
        centralHeader.writeUInt32LE(crc, 16);
        centralHeader.writeUInt32LE(compressed.length, 20);
        centralHeader.writeUInt32LE(raw.length, 24);
        centralHeader.writeUInt16LE(nameBuf.length, 28);
        centralHeader.writeUInt16LE(0, 30);
        centralHeader.writeUInt16LE(0, 32);
        centralHeader.writeUInt16LE(0, 34);
        centralHeader.writeUInt16LE(0, 36);
        centralHeader.writeUInt32LE((unixMode << 16) >>> 0, 38);
        centralHeader.writeUInt32LE(offset, 42);

        centralParts.push(centralHeader, nameBuf);
        offset += localHeader.length + nameBuf.length + compressed.length;
    }

    const centralDir = Buffer.concat(centralParts);
    const eocd = Buffer.alloc(22);
    eocd.writeUInt32LE(0x06054b50, 0);
    eocd.writeUInt16LE(0, 4);
    eocd.writeUInt16LE(0, 6);
    eocd.writeUInt16LE(entries.length, 8);
    eocd.writeUInt16LE(entries.length, 10);
    eocd.writeUInt32LE(centralDir.length, 12);
    eocd.writeUInt32LE(offset, 16);
    eocd.writeUInt16LE(0, 20);

    return Buffer.concat([...localParts, centralDir, eocd]);
}

export const getStaticPaths: GetStaticPaths = async () => {
    const skills = await getSortedSkills();
    return skills.map((skill) => ({
        params: { slug: skill.id },
        props: { skill },
    }));
};

export const GET: APIRoute = ({ props }) => {
    const skill = props.skill as EnrichedSkill;
    const entries: ZipEntryInput[] = [
        {
            name: `${skill.id}/SKILL.md`,
            data: Buffer.from(`${skill.rawSkillMd}\n`, 'utf8'),
        },
        ...skill.files.map((file) => ({
            name: `${skill.id}/${file.path}`,
            data: Buffer.from(`${file.content}\n`, 'utf8'),
            executable: /\.(py|sh|bash|zsh)$/.test(file.name),
        })),
    ];

    const body = buildZip(entries);
    return new Response(new Uint8Array(body), {
        headers: {
            'Content-Type': 'application/zip',
            'Content-Disposition': `attachment; filename="${skill.id}.zip"`,
        },
    });
};
