// Load the shell once, before feature modules look up their anchors.
import './platform.js';
import './mount.js';
import './chrome.js';
import './library.js';
import './dialogs.js';
import '../commands/main.js';
import '../progress/notices.js';
import './language.js';
import './submission.js';
