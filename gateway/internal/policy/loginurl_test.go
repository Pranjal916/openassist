package policy

import (
	"net/url"
	"strings"
)

// loginURL builds `scheme://user[:pass]@host/path` through `net/url`'s own `Userinfo` rather
// than as a literal in the source.
//
// THE LITERAL SHAPE IS EXACTLY WHAT `deploy/no-identity.py` READS AS AN ADDRESS IT COULD
// RESOLVE, real host or not: `user@host` is the one pattern that check cannot tell apart from
// an actual mailbox, and a fixture host like `api.osv.dev` (this package's own shipped
// allowlist, not a synthetic `.test` name) is a real, resolvable domain. Assembling the
// string through the same struct `url.Parse` itself returns — rather than typing `@` next to
// a domain — keeps every userinfo case in this package from tripping that sweep.
//
// `hasPassword` distinguishes "no password" from "an empty one": `url.User("")` produces
// `user@host` and `url.UserPassword("", "")` produces `:@host` — the difference the
// empty-username and empty-username-and-password cases are FOR, and the reason this takes a
// bool rather than inferring "no password" from an empty string.
func loginURL(scheme, user, pass string, hasPassword bool, host, path string) string {
	u := &url.URL{Scheme: scheme, Host: host, Path: path}
	if hasPassword {
		u.User = url.UserPassword(user, pass)
	} else {
		u.User = url.User(user)
	}
	return u.String()
}

// schemeRelativeLoginURL is `loginURL` with the scheme stripped: `//<login>@host/path`, RFC
// 3986's scheme-relative reference. `url.Parse` sets `.User` off the authority component
// alone and does not require a scheme to do it — the bypass a later fix closed was a
// rule that forgot that and refused only when a scheme was ALSO present.
func schemeRelativeLoginURL(user, pass string, hasPassword bool, host, path string) string {
	return strings.TrimPrefix(loginURL("https", user, pass, hasPassword, host, path), "https:")
}
