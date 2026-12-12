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
    bio: '这里用于展示个人定位与简短自我介绍。后续第 2 步接入像素赛博朋克风格与定制头像后，只需替换此处文案与头像资源即可全站生效。',
    // 第 2 步接入风格化像素头像时，填入图片路径（如 '/avatar.png' 或静态导入资源）
    avatarSrc: '' as string,
    avatarAlt: '个人风格化头像',
    links: [
        { label: 'GitHub', href: 'https://github.com/Nemo5749', external: true },
        { label: 'RSS', href: '/rss.xml', external: false },
    ] satisfies SocialLink[],
};
