/** Customer logos for the "trusted by" strip on the homepage.
 *
 *  EMPTY ON PURPOSE. A logo on a marketing page is a statement that the company
 *  is a customer and agreed to be shown, and a company's logo is its trademark.
 *  Add an entry only when you hold written permission (an email is enough, keep
 *  it). The strip renders nothing at all while this list is empty.
 *
 *  To add one:
 *    1. Put the logo file in frontend/public/customers/ (SVG or a transparent
 *       PNG about 240px wide, in a single colour if you can).
 *    2. Add { name, file } below. `url` is optional and only if they asked for a link.
 *
 *  Example (do not add this one, it is not a real customer):
 *    { name: "Example Co", file: "/customers/example-co.svg", url: "https://example.com" }
 */
export interface CustomerLogo { name: string; file: string; url?: string }

export const CUSTOMER_LOGOS: CustomerLogo[] = [];
