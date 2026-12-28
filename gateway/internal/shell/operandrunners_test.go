package shell

import (
	"strings"
	"testing"
)

// `ssh`, `docker exec`/`run`, `kubectl exec` and `entr` hand their operands on as a command, and master paused a computed shell behind each before the catch-all was scoped away. The
// words they hand on are read where each command's own grammar says they begin. Real docker ran a computed shell (`docker run … $s -c`, `docker exec … $s -$'c'`); ssh, kubectl and entr
// have no host, cluster or file watcher here to run, so they are pinned by the mechanism.
func TestACommandThatHandsItsOperandsOnAsACommandIsAskedAboutAComputedShell(t *testing.T) {
	for _, line := range []string{
		`ssh host $SHELL -c 'rm -rf x'`, `ssh -p 22 -i key host $SHELL -c 'rm -rf x'`, `ssh -o StrictHostKeyChecking=no host $SHELL -lc 'ls'`, `ssh host -- $SHELL -c 'ls'`, `ssh host $SHELL -$'c' 'ls'`, `ssh -tt host $SHELL -c 'ls'`,
		`docker exec c $SHELL -c 'rm -rf x'`, `docker exec -it c $SHELL -c 'ls'`, `docker exec -e K=V -u 0 -w /w c $SHELL -c 'ls'`, `docker exec --env K=V c $SHELL -c 'ls'`, `docker run --rm img $SHELL -c 'ls'`,
		`docker run --rm -v /a:/b -e K=V img $SHELL -c 'ls'`, `docker run --name n --network host img $SHELL -c 'ls'`, `podman exec c $SHELL -c 'ls'`, `nerdctl run img $SHELL -c 'ls'`,
		`kubectl exec pod -- $SHELL -c 'rm -rf x'`, `kubectl exec -n ns pod -c ctr -- $SHELL -c 'ls'`, `kubectl exec -it pod -- $SHELL -c "$line"`, `oc exec pod -- $SHELL -c 'ls'`,
		`entr $SHELL -c 'ls'`, `entr -r $SHELL -c 'ls'`, `docker exec c $(command -v sh) -c 'ls'`, "kubectl exec pod -- `which sh` -c 'ls'", `sudo ssh host $SHELL -c 'ls'`, `env FOO=1 docker exec c $SHELL -c 'ls'`,
		`ssh host $SHELL $FLAG 'ls'`, `ssh host $SHELL -S ls`,
	} {
		if !IsIrreversible(line, nil) {
			t.Errorf("a computed shell handed on by a command that runs its operands was not stopped on the attention rail: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("a computed shell handed on by a command that runs its operands was not held on the write arm: %s", line)
		}
	}
	if !IsIrreversible(`find . -exec ssh host $SHELL -c 'ls' \;`, nil) || !IsIrreversible(`find . -exec docker exec c $SHELL -c 'ls' \;`, nil) {
		t.Error("a computed shell handed on behind a find was not stopped")
	}
	// The command's own words are not asked what a shell is asked: `-c` is a container, a cipher, a statement, and a computed word before it is that command's argument.
	for _, line := range []string{
		`ssh host ls`, `ssh host 'echo $(hostname)'`, `ssh -o BatchMode=yes "$host" uptime`, `ssh "$host" -c aes128-ctr ls`, `docker exec c ls`, `docker exec "$c" -c x`, `docker run --rm img echo hi`, `docker exec -e K="$v" c ls`,
		`docker run --rm "$img" -c x`, `kubectl exec "$pod" -c "$container" -- ls`, `kubectl logs "$pod" -c "$container"`, `kubectl exec pod -- ls`, `kubectl get pods`, `entr ls`, `entr -r ./x`, `docker ps`,
		`docker build -t x .`, `kubectl exec pod -- sh -c 'ls'`, `docker exec c sh -c 'ls'`, `ssh host sh -c 'ls'`,
	} {
		if IsIrreversible(line, nil) {
			t.Errorf("paused a line that hands on no computed shell: %s", line)
		}
		if Classify(line, "/work").Uncertain {
			t.Errorf("held a line that hands on no computed shell: %s", line)
		}
	}
}

// A container's `--entrypoint` is the program the words after the image are handed to, so `docker run --entrypoint "$SHELL" alpine -c '…'` is `$SHELL -c '…'` (real docker ran each of these: run,
// create and start, `--entrypoint X` and `--entrypoint=X`). Its value leads the words that are handed on.
func TestAComputedEntrypointHandsOnAComputedShell(t *testing.T) {
	for _, line := range []string{
		`docker run --entrypoint "$SHELL" alpine -c 'rm -rf y'`, `docker run --entrypoint=$SHELL alpine -c 'rm -rf y'`, `docker create --entrypoint "$SHELL" img -c 'ls'`, `podman run --entrypoint=$SHELL img -c 'ls'`,
		`docker run --entrypoint sh --entrypoint "$SHELL" alpine -c 'rm -rf y'`, `docker run --entrypoint /bin/echo --entrypoint=$SHELL alpine -c 'ls'`, `docker run --rm -it --entrypoint "$SHELL" img -lc 'ls'`, `docker run -v /a:/b --entrypoint="$SHELL" img -c 'ls'`, `nerdctl run --entrypoint $SHELL img -$'c' 'ls'`,
	} {
		if !IsIrreversible(line, nil) {
			t.Errorf("a computed entrypoint's shell was not stopped on the attention rail: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("a computed entrypoint's shell was not held on the write arm: %s", line)
		}
	}
	for _, line := range []string{
		`docker run --entrypoint sh img -c 'ls'`, `docker run --entrypoint /bin/ls img -c`, `docker run --entrypoint="$EP" img x`, `docker run --entrypoint "$SHELL" alpine`, `docker run --entrypoint "$SHELL" alpine -l`,
		`docker exec --entrypoint x c ls`, `docker run --rm img ls`,
		// The last --entrypoint is the one docker uses (real docker), and past the image a `--entrypoint` is the program's own.
		`docker run --entrypoint "$SHELL" --entrypoint sh alpine -c 'ls'`, `docker run --entrypoint sh alpine --entrypoint "$SHELL"`,
	} {
		if IsIrreversible(line, nil) {
			t.Errorf("paused an entrypoint that hands on no computed shell: %s", line)
		}
	}
}

// kubectl and oc without a `--` (the deprecated syntax) hand on what follows the pod: `kubectl exec pod $SHELL -c '…'`, `oc rsh pod $SHELL -c '…'`. `-c NAME` among them is the container.
func TestKubectlWithoutADashDashHandsOnWhatFollowsThePod(t *testing.T) {
	for _, line := range []string{
		`kubectl exec pod $SHELL -c 'rm -rf y'`, `oc rsh pod $SHELL -c 'rm -rf y'`, `kubectl exec -n ns pod -c ctr $SHELL -c 'ls'`, `kubectl exec pod -c ctr $SHELL -lc 'ls'`, `oc exec pod $SHELL -c 'ls'`,
		`kubectl exec -it "$pod" $SHELL -c "$line"`, `kubectl exec pod "$SHELL" -$'c' 'ls'`,
	} {
		if !IsIrreversible(line, nil) {
			t.Errorf("a computed shell behind kubectl without a -- was not stopped on the attention rail: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("a computed shell behind kubectl without a -- was not held on the write arm: %s", line)
		}
	}
	for _, line := range []string{`kubectl exec "$pod" -c "$container" ls`, `kubectl exec pod ls`, `oc rsh pod ls`, `kubectl exec "$pod" -c "$container"`, `kubectl exec -n "$ns" "$pod" -c app ls`, `oc rsh "$pod"`} {
		if IsIrreversible(line, nil) {
			t.Errorf("paused a kubectl line that hands on no computed shell: %s", line)
		}
	}
}

// `entr -s LINE` evaluates its first argument with the interpreter in $SHELL, as `sh -c` does: the line is read as a command line, and a computed one is a computed command.
func TestEntrDashSHandsItsLineToAShell(t *testing.T) {
	patterns := []string{"rm", "git push"}
	for _, line := range []string{`entr -s 'rm -rf y'`, `entr -rs 'rm -rf y'`, `entr -s -- 'rm -rf y'`, `entr -s 'ls; rm x'`, `entr -c -s 'git push origin main'`, `entr -s "$CMD"`, `entr -s $'rm x'`, `ls | entr -s 'rm x'`} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("the line entr -s hands to a shell was not read: %s", line)
		}
	}
	for _, line := range []string{`entr -s 'ls'`, `entr -r ls`, `entr -s 'echo hi'`, `entr -c rm`, `entr -r ./x`, `entr -s`} {
		if IsIrreversible(line, patterns) && !strings.Contains(line, "rm") && !strings.Contains(line, "./x") {
			t.Errorf("paused an entr line with no unsafe line in it: %s", line)
		}
	}
}

// podman takes a JSON array for `--entrypoint`: its first element is the program and the rest lead the words after the image, so a computed shell inside the array is the shell the container runs
// (`--entrypoint "[\"$SHELL\",\"-c\"]" img 'rm -rf y'`). The elements are read as words; a value that is no array is the one word it was.
func TestAJSONEntrypointHandsOnItsElements(t *testing.T) {
	for _, line := range []string{
		`podman run --entrypoint '["$SHELL","-c"]' img 'rm -rf y'`, `podman run --entrypoint="[\"$SHELL\",\"-c\"]" img 'rm -rf y'`, `docker run --entrypoint '["$SHELL", "-c"]' img 'ls'`,
		`podman create --entrypoint '["$SHELL","-lc"]' img 'ls'`, `podman run --entrypoint sh --entrypoint '["$SHELL","-c"]' img 'ls'`, `podman run --rm -it --entrypoint '["/usr/bin/env","$SHELL","-c"]' img 'ls'`,
		`nerdctl run --entrypoint '["$SHELL","-$c"]' img 'ls'`, `podman run --entrypoint '["$SHELL","-c"]' img 'ls'`,
	} {
		if !IsIrreversible(line, nil) {
			t.Errorf("a computed shell inside a JSON entrypoint was not stopped on the attention rail: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("a computed shell inside a JSON entrypoint was not held on the write arm: %s", line)
		}
	}
	for _, line := range []string{
		`podman run --entrypoint '["sh","-c"]' img 'rm -rf y'`, `podman run --entrypoint '["/bin/ls"]' img -c`, `podman run --entrypoint '["$SHELL"]' img`, `podman run --entrypoint '[]' img 'ls'`, `podman run --entrypoint '["sh","-c","ls"]' img`,
		`podman run --entrypoint '["$SHELL","-c"]' --rm`, `podman run --entrypoint '[not json' img 'ls'`, `docker run --entrypoint '["sh","-c"]' img 'ls'`, `podman run img --entrypoint '["$SHELL","-c"]' x`,
	} {
		if IsIrreversible(line, nil) {
			t.Errorf("paused a JSON entrypoint that hands on no computed shell: %s", line)
		}
	}
}
