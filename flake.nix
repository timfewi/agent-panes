{
  description = "Agent and repository picker for tmux and Kitty, written in Blood";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/c4761e97a7a1219b83355ea42658cecc5f6d9b40";

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      each = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      packages = each (
        pkgs:
        let
          blood = pkgs.callPackage ./nix/blood.nix { };
          agent-panes = pkgs.callPackage ./nix/package.nix { inherit blood; };
        in
        {
          inherit agent-panes blood;
          default = agent-panes;
        }
      );
      devShells = each (pkgs: {
        default = pkgs.mkShell {
          packages = [
            self.packages.${pkgs.stdenv.hostPlatform.system}.blood
            pkgs.clang
            pkgs.git
            pkgs.tmux
            pkgs.python3
          ];
          BLOOD_CC = "${pkgs.clang}/bin/clang";
          BLOOD_TOOLCHAIN_AUTO = "0";
        };
      });
      homeModules.default = import ./nix/home.nix self;
      checks = each (
        pkgs:
        let
          inherit (self.packages.${pkgs.stdenv.hostPlatform.system}) agent-panes;
        in
        {
          inherit agent-panes;
          tmux =
            pkgs.runCommand "agent-panes-tmux-tests"
              {
                nativeBuildInputs = [
                  pkgs.bash
                  pkgs.git
                  pkgs.python3
                  pkgs.tmux
                ];
                AGENT_PANES_BIN = "${agent-panes}/bin/agent-panes";
                AGENT_PANES_BINDINGS = "${agent-panes}/share/agent-panes";
                TERMINFO_DIRS = "${pkgs.ncurses}/share/terminfo";
              }
              ''
                python3 -B ${./tests/terminals.py}
                touch "$out"
              '';
        }
      );
      formatter = each (pkgs: pkgs.nixfmt);
    };
}
