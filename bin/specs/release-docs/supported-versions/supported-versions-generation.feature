@domain:release-docs @area:supported-versions @from:bin/generate-supported-versions
Feature: Publishing the supported versions list
  Turns the nginx and base image versions tracked under deps/ into the list of versions that the project builds against.

  Background:
    Given The maintainer runs the generator from the repository root

  @id:bin.release-docs.supported-versions.003 @rule:release-docs.supported-versions.lists-tracked-versions @inferred @source:bin/generate-supported-versions.py#main
  Scenario: The supported versions list records the tracked nginx and OS versions
    Given the manifests under deps/ track nginx mainline 1.27.3 and nginx stable 1.26.2
    And they track alpine 3.20.3, debian 12.7, ubuntu 24.04, fedora 41, almalinux 9.4-minimal-20241101 and amazonlinux 2023.6.20241028.0
    When the maintainer generates the supported versions
    Then the supported versions file lists eight lines in this order: nginx_mainline, nginx_stable, almalinux, alpine, amazonlinux, debian, fedora, ubuntu
    And the line nginx_mainline reads nginx_mainline=1.27.3
    And the line alpine reads alpine=3.20.3
    And the line almalinux reads almalinux=9.4-20241101
    And the generated content is printed for the maintainer

  @id:bin.release-docs.supported-versions.004 @rule:release-docs.supported-versions.abort-without-overwrite @inferred @source:bin/generate-supported-versions.py#main
  Scenario Outline: Generation stops and keeps the old list when a tracked version is not acceptable
    Given <change> in a manifest under deps/
    When the maintainer generates the supported versions
    Then the command exits with a failure status
    And an error containing <message> is shown
    And the existing supported versions file is left unchanged

    Examples:
      | change                                   | message                                                     |
      | nginx mainline is set to 1.32.0          | nginx 1.32.0 is a stable release (even minor version)       |
      | nginx stable is set to 1.31.10           | nginx 1.31.10 is a mainline release (odd minor version)     |
      | nginx mainline is set to 1.31.10-alpine  | is not a plain <x>.<y>.<z> version                          |
      | almalinux is set to 10-kitten-20261116   | does not look like <release>-minimal-<yyyymmdd>             |
      | debian is set to 13.8-slim               | does not look like <release>.<point release>                |
      | ubuntu is set to 26.10                   | does not look like <yy>.04, an LTS release                  |
      | the fedora line is removed               | no `FROM` line for fedora                                   |
      | an image is pinned by digest             | expected `FROM <image>:<tag>`                               |
