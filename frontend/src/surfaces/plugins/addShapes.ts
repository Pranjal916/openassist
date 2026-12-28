/* The shapes the console takes for what Add sends, copied from where the console holds them: a drift test (`tests/add-shapes-drift.test.ts`) reads the Python and fails
 * when either side moves, since a form that accepts what the console refuses sends the owner to the install page to find it out. */

/** A package's address: `URL` and `MAX_URL` in `core/workload/fetch.py`. An exact lowercase host and a path, with no port, user name, query, fragment or dot segment. */
export const PACKAGE_URL_SOURCE = "https://[a-z0-9][a-z0-9.-]{0,251}[a-z0-9](?:/(?!\\.{1,2}(?:/|$|#))(?:(?!%2[eE])[A-Za-z0-9._~%@+-])*){1,32}";
export const MAX_URL = 450;
export const PACKAGE_URL = new RegExp(`^${PACKAGE_URL_SOURCE}$`);

export const SHA256 = /^[0-9a-fA-F]{64}$/;
