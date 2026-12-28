/* THE PAGE COLUMN: where a page sits in the room. The prototype draws every page at one width, centred (976 px of content), and a few narrower (about 700):
 * Today, one task and one run of it, Advanced, a page that does not exist. A view does not state its own width, so a page dropped into the product lines up with the rest.
 * Chat and Watch fill the height of the same column; their own thread width is the thread's. */
const NARROW = [/^\/today$/, /^\/tasks\/[^/]+(\/runs\/[^/]+)?$/, /^\/settings\/advanced$/, /^\/plugins\/install\/[^/]+\/done$/];

/** The pages that fill the content area, as wide as the room goes: a drawing laid out in fixed columns (the Overview's map), which at 976 px would be set smaller than it was drawn. */
const WIDE = [/^\/overview$/];

/** Whether this address is drawn in the narrow column. An address that is no page is, by the same rule `NotFound` is drawn by: the caller says so. */
export const narrowColumn = (pathname: string): boolean => NARROW.some((re) => re.test(pathname.replace(/\/+$/, "") || "/"));

/** Whether this address fills the content area instead of the page column. */
export const wideColumn = (pathname: string): boolean => WIDE.some((re) => re.test(pathname.replace(/\/+$/, "") || "/"));
