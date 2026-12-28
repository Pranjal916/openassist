package outbound

import "testing"

// The source ACL the sentinel's dispatcher and the edge both hold: the four hosts by exact name, https on the default port, nothing riding.
func TestASourceDownloadReachesOnlyTheFourHosts(t *testing.T) {
	for url, ok := range map[string]bool{
		"https://codeload.github.com/pallets/itsdangerous/tar.gz/HEAD":                  true,
		"https://pypi.org/pypi/pytest/json":                                             true,
		"https://files.pythonhosted.org/packages/6b/77/x/pytest-8.3.3-py3-none-any.whl": true,
		"https://registry.npmjs.org/left-pad/-/left-pad-1.3.0.tgz":                      true,
		"https://api.github.com/repos/a/b/tarball":                                      false, // on the egress allowlist, not a source host
		"https://github.com/a/b/archive/HEAD.tar.gz":                                    false,
		"http://pypi.org/pypi/pytest/json":                                              false,
		"https://pypi.org:8443/pypi/pytest/json":                                        false,
		"https://x:y@example.com/pypi/pytest/json":                                      false,
		"https://pypi.org/pypi/pytest/json?leak=1":                                      false,
		"https://pypi.org.evil.example/pypi/pytest/json":                                false,
	} {
		if err := SourceURLAllowed(url); (err == nil) != ok {
			t.Errorf("%s: allowed=%v, want %v (%v)", url, err == nil, ok, err)
		}
	}
}
