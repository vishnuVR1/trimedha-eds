# Rules for generated EDS blocks

JavaScript
- Vanilla ES modules. No framework, no npm package, no CDN, no build step.
- `block.js` exports one default function: `export default function decorate(block)`. It may be async.
- `block` already contains the author's content: each child div is a table row, each grandchild div is a cell.
- Authors leave cells empty, skip them, or add extra rows. Never assume a cell or its child exists.
- A brand-new block has every cell empty, or no rows at all. It must not throw. Use optional chaining and early returns.
- In Universal Editor projects (when `moveInstrumentation` is an available helper), call `moveInstrumentation(from, to)` whenever you replace a row or an image, or authors can no longer select it.
- Move the author's existing nodes into the new structure. Do not rebuild their text from strings.
- Do not use eval, document.write, or innerHTML with authored content.
- Import only from `../../scripts/aem.js`, `../../scripts/scripts.js` or `../fragment/fragment.js`, with the `.js` extension, and only names listed as available helpers.
- Never edit `scripts/aem.js`.
- Airbnb ESLint style: 2 spaces, single quotes, semicolons, trailing commas, lines up to 100 characters.

CSS
- Every selector includes the block class, e.g. `.cards .cards-card-body`. Never style bare elements, `:root` or `body`.
- Do not use the names `<block>-wrapper` or `<block>-container`; EDS puts those on the section.
- Use the project's CSS variables for color, font and size before writing literal values.
- Reserve space for images with `aspect-ratio`, so the page does not jump when they load. Let long words wrap.
- Mobile first. Use `@media (width >= 900px)` range syntax for larger screens.
- Stylelint standard config: lower-specificity selectors come before higher ones, a blank line between rules.

Accessibility
- Prefer native elements (`details`, `button`, `ul`) over ARIA on divs.
- Everything interactive works by keyboard, shows focus, and has an accessible name.
- Respect `prefers-reduced-motion` when animating.

Content model
- An author must be able to fill it in from a Word or Google Docs table without instructions.
- At most 4 cells per row. Use headings, links and images as authors normally write them.
- Use a block variant (`Cards (compact)`) for a visual option, not a configuration cell.
