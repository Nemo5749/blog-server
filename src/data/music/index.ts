import catLyrics from './le-bal-des-chats.json';

export type Edition = 'hills' | 'lake';
export interface Track {
    title: string;
    artist?: string;
    originalTitle?: string;
    cover?: string;
    url: string;
    duration: number;
    lines: [number, string, string?][];
}

const hills: Track[] = [
    {
        title: '猫咪舞会',
        originalTitle: 'Le Bal des chats',
        artist: 'Cécile Corbel',
        url: '/music/hills/le-bal-des-chats.opus',
        cover: '/music/hills/le-bal-des-chats.jpg',
        duration: 131.51,
        lines: catLyrics as Track['lines'],
    },
];

const lake: Track[] = [
    {
        title: '流水', artist: '龚一', url: '/music/lake/liu-shui.opus', duration: 368.81,
        lines: [[0, '流水 · 龚一']],
    },
];

export const playlists = {
    hills: { name: '山间歌单', tracks: hills, quotes: ['风吹过麦田，汤正好。', '赶路之前，先坐一会儿。'] },
    // Shuffle plays the list in a fresh random order each round and loops forever.
    lake: { name: '湖畔歌单', tracks: lake, quotes: ['我来问道无余说，云在青天水在瓶'], shuffle: true },
};

export const clock = (s: number) => Math.floor(s / 60) + ':' + String(Math.floor(s % 60)).padStart(2, '0');
