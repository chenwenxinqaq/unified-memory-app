import { t } from './i18n.js';

// Only installed release identifiers select these labels. Never translate remote release notes.
const highlights = {
  '0.1.52':'If your custom backend is incompatible, you can use the built-in version without losing your configuration. Upgrading from 0.1.50 or earlier without saved session settings enables cross-project search of connected sources. Turn it off in Clients.',
  '0.1.51':'Switch between Classic and Bento in Display & shortcuts. If you haven’t configured session search, it now searches connected sources across projects by default. Change or disable it in Clients.',
  '0.1.50':'Search links to sections and lines. Documents over 4,000 characters open as summaries. Read by line or use full=true.',
  '0.1.49':'Save defaults in Clients and adjust individual connections. AGY can review silently. Codex prompts no longer interrupt the first review.',
  '0.1.48':'Library descriptions guide automatic writes. Shared libraries need descriptions. Unclear entries stay personal.',
  '0.1.47':'Choose English, Simplified Chinese or the system language in Display & shortcuts.',
  '0.1.46':'Opt in to cross-project conversation search per client. Exclude folders and use a local index to find corrections.',
  '0.1.45':'Optional session lookup finds original messages and corrections by project and source.',
  '0.1.44':'Read beside the list in narrow windows, edit with a split preview and see plan usage.',
  '0.1.43':'View agent usage, refresh Antigravity on demand and connect DeepSeek Harness rules.',
  '0.1.42':'Simpler environment checks, visible memory scope, better Chinese search and web updates.',
  '0.1.41':'Desktop updates can sync the installed CLI. Long documents keep headings in order.',
  '0.1.40':'More accurate search, focused snippets and shorter outlines.',
  '0.1.39':'Restored activity trends and improved previews, compact actions and daily upkeep.',
  '0.1.38':'Browse by layer. Review and merge memories in Needs attention.',
};

export function receipt(notice) {
  const {message, highlight, detail, receipt:info} = notice;
  if (!info) return {title:message, highlight, detail};
  const title = t('notice_'+info.title, info.version);
  if (!info.phase) return {title, detail:info.fallback ? t('rollbackHint') : detail};
  return {
    title,
    highlight:highlight && (lang => lang === 'en' ? highlights[info.release] || highlight : highlight),
    detail:[info.cli !== 'absent' && t('cli_'+info.cli), t('phase_'+info.phase)],
  };
}
