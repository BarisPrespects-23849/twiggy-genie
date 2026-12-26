/**
 * A form that is sent before the page's scripts run would be sent by the browser itself: the page loads again and
 * everything typed is gone. This one line of script is part of the page, so it is there first. It holds such a form back
 * and marks it; the form sends itself once it can (`useEarlySubmit`).
 */
export const EARLY = `document.addEventListener("submit",function(e){var f=e.target;if(!("ready" in f.dataset)){e.preventDefault();f.dataset.early=""}},true)`;
