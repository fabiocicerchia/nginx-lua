@domain:dependencies @area:build-environment @from:bin/generate-deps-env
Feature: Generating the pinned dependency environment
  Serves maintainers and the dependency-sync workflow by turning the versions tracked in deps/modules/modules.yml into the environment file of upstream versions and SHA256 checksums that image builds consume.

  Background:
    Given The generator reads the tracked versions from the module manifest, asks GitHub only what lua-resty-core requires, and prints the environment file to standard output; progress and warnings go to standard error.

  @id:bin.dependencies.build-environment.001 @rule:dependencies.build-environment.resty-core-lua-module-pair-consistent @inferred @source:bin/generate-deps-env.py#get_resty_core_required_lua_module
  Scenario: The Lua module version always matches what lua-resty-core requires
    Given lua-resty-core 0.1.35rc3 requires ngx_lua_version 10032 in its base.lua
    And the manifest tracks lua-nginx-module at the stable tag v0.10.31, older than the verified RC 0.10.32rc8
    When the maintainer generates the dependency environment file
    Then the file pins lua-nginx-module to 0.10.32rc8
    And the file pins lua-resty-core to 0.1.35rc3
    And the progress output says lua-resty-core 0.1.35rc3 pins lua-nginx-module to 0.10.32rc8

  @id:bin.dependencies.build-environment.002 @rule:dependencies.build-environment.resty-core-rc-floor @inferred @source:bin/generate-deps-env.py#main
  Scenario Outline: A verified release candidate is kept until a stable lua-resty-core release catches up
    Given the verified lua-resty-core pin is 0.1.35rc3
    And the manifest tracks lua-resty-core at the stable tag <latest_stable>
    When the maintainer generates the dependency environment file
    Then the file pins lua-resty-core to <pinned>

    Examples:
      | latest_stable | pinned    |
      | 0.1.32        | 0.1.35rc3 |
      | 0.1.34        | 0.1.35rc3 |
      | 0.1.35        | 0.1.35    |
      | 0.1.36        | 0.1.36    |

  @id:bin.dependencies.build-environment.003 @rule:dependencies.build-environment.stream-lua-commit-matches-resty-core @inferred @source:bin/generate-deps-env.py#resolve_stream_lua_commit
  Scenario: The stream Lua module is pinned to a commit at the API version lua-resty-core requires
    Given lua-resty-core requires stream API version 18
    When the maintainer generates the dependency environment file
    Then the stream Lua module is pinned to the commit tracked in the manifest if that commit is at API version 18
    And otherwise to the commit just before the one that bumps the API version to 19
    And if 18 is still the current API version of the default branch, to its newest commit
    And the run fails if the commit found is not at API version 18

  @id:bin.dependencies.build-environment.004 @rule:dependencies.build-environment.other-deps-follow-manifest @inferred @source:bin/tracked_versions.py#module_versions
  Scenario: Other dependencies are pinned to the version tracked in the manifest
    Given the manifest tracks one dependency at the release tag v1.2.3 and another at a full commit SHA
    When the maintainer generates the dependency environment file
    Then the file pins the first dependency to 1.2.3
    And the file pins the second dependency to that commit
    And the run stops with an error if the manifest and the dependency list do not name the same repositories

  @id:bin.dependencies.build-environment.005 @rule:dependencies.build-environment.checksum-per-dependency @inferred @source:bin/generate-deps-env.py#compute_sha256 @questionable
  Scenario: Every dependency gets a SHA256 checksum of its source archive, or a recompute marker
    Given a dependency archive cannot be downloaded
    When the maintainer generates the dependency environment file
    Then a warning naming the URL is written to standard error
    And that dependency's checksum is RECOMPUTE_REQUIRED
    And other dependencies keep their real SHA256 digests

  @id:bin.dependencies.build-environment.006 @rule:dependencies.build-environment.generation-fails-without-output-on-upstream-error @inferred @source:bin/generate-deps-env.py#main
  Scenario: Generation stops without printing a file when upstream data cannot be resolved
    Given the manifest is rejected, or GitHub returns an error when resolving what lua-resty-core requires
    When the maintainer generates the dependency environment file
    Then the run exits with an error
    And no environment file is printed
