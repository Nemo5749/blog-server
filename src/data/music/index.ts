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
        title: '麦田来信', url: '/music/lake/wheat.mp3', duration: 36,
        lines: [
            [0, '风从山谷来'], [4.5, '轻轻翻过一页麦浪'], [9, '细细的田埂上'], [13.5, '影子比脚步还长'],
            [18, '你把夏天折进信封'], [22.5, '留一角给晚霞'], [27, '等炊烟升起的时候'], [31.5, '我就沿着香气回家'],
        ],
    },
    {
        title: '灯火归途', url: '/music/lake/lamplight.mp3', duration: 40,
        lines: [
            [0, '晚钟落在小桥旁'], [5, '溪水把月亮带向远方'], [10, '最后一班马车走了'], [15, '石板路还留着暖意'],
            [20, '窗里亮起一盏小灯'], [25, '炉边的木柴轻轻响'], [30, '推开门，放下行囊'], [35, '小小的屋里，夜还很长'],
        ],
    },
];

export const playlists = {
    hills: { name: '山间歌单', tracks: hills, quotes: ['风吹过麦田，汤正好。', '赶路之前，先坐一会儿。'] },
    lake: { name: '湖畔歌单', tracks: lake, quotes: ['晚风拂过湖面。', '等一等，看水里的云。'] },
};

export const clock = (s: number) => Math.floor(s / 60) + ':' + String(Math.floor(s % 60)).padStart(2, '0');
