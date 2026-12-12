export interface SocialLink {
    label: string;
    href: string;
    external?: boolean;
}

export const siteProfile = {
    siteName: '个人手记',
    handle: '@nemo',
    authorName: 'Nemo',
    role: 'Developer · Builder',
    statusLabel: 'STATUS: ONLINE',
    tagline: '记录工程实践、工具链折腾与技术笔记的个人站点。',
    bio: '专注全栈工程、DevOps 自动化与轻量工具链实践。这里存放经过实测的部署手册、排错记录与技术手记。',
    avatarSrc: '/avatar.jpg',
    avatarAlt: 'Nemo 个人封面图',
    avatarPixelated: false,
    links: [
        { label: 'GitHub', href: 'https://github.com/Nemo5749', external: true },
    ] satisfies SocialLink[],
};
