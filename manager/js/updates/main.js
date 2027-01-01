// Subscribe only to the updater available in this window.
import { bindCli } from './cli.js';
import { bindDesktop } from './desktop.js';

const trigger = document.getElementById('cli-update-check');
if (trigger) bindCli(trigger);
if (window.umemDesktop) bindDesktop(window.umemDesktop);
