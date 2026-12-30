self:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.programs.agent-panes;
  share = "${cfg.package}/share/agent-panes";
in
{
  options.programs.agent-panes = {
    enable = lib.mkEnableOption "agent-panes";
    package = lib.mkOption {
      type = lib.types.package;
      default = self.packages.${pkgs.stdenv.hostPlatform.system}.agent-panes;
      description = "The agent-panes package containing the binary and bindings.";
    };
    tmux = lib.mkEnableOption "the tmux agent workspace and next-agent bindings";
    kitty = lib.mkEnableOption "the Kitty agent workspace and next-agent bindings";
    extras = lib.mkEnableOption "the optional pane preview and repository bindings";
    root = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "Absolute directory for repository scans and Git previews.";
    };
  };

  config = lib.mkIf cfg.enable {
    home.packages = [ cfg.package ];
    home.sessionVariables.AGENT_PANES_ROOT = lib.mkIf (cfg.root != null) cfg.root;
    programs.tmux.extraConfig = lib.mkIf cfg.tmux (
      "source-file ${share}/tmux.conf\n"
      + lib.optionalString cfg.extras "source-file ${share}/tmux-extras.conf\n"
    );
    programs.kitty.extraConfig = lib.mkIf cfg.kitty (
      "include ${share}/kitty.conf\n"
      + lib.optionalString cfg.extras "include ${share}/kitty-extras.conf\n"
    );
  };
}
