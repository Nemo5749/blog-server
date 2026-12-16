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
    tagline: '记录工程实践、工具链折腾与技术笔记的个人站点。',
    bio: '专注全栈工程、DevOps 自动化与轻量工具链实践。这里存放经过实测的部署手册、排错记录与技术手记。',
    avatarSrc: '/avatar.jpg',
    avatarAlt: 'Nemo 的头像：一个围着蓝围巾、闭眼打盹的 Q 版小精灵',
    links: [
        { label: 'GitHub', href: 'https://github.com/Nemo5749', external: true },
    ] satisfies SocialLink[],
};

export const github = siteProfile.links[0].href;
export const repository = github + '/blog-server';
export const projectPath = '/projects/blog-server/';
export const stack = ['Astro', 'Tailwind CSS', 'Docker', 'Caddy'];
