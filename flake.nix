{
  description = "Home Assistant custom component: Trade Republic";

  inputs.nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";

  outputs =
    { self, nixpkgs }:
    let
      forAllSystems = nixpkgs.lib.genAttrs [
        "x86_64-linux"
        "aarch64-linux"
      ];
    in
    {
      # pkgs.home-assistant-custom-components.traderepublic
      overlays.default = final: prev: {
        home-assistant-custom-components = prev.home-assistant-custom-components // {
          traderepublic = final.callPackage ./nix/package.nix { };
        };
      };

      packages = forAllSystems (
        system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
        in
        {
          traderepublic = pkgs.callPackage ./nix/package.nix { };
          default = self.packages.${system}.traderepublic;
        }
      );

      formatter = forAllSystems (system: nixpkgs.legacyPackages.${system}.nixfmt);
    };
}
