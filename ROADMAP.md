# Roadmap

This is what we plan to do next, in rough order. There are no dates, and anything here can change. The [CHANGELOG](CHANGELOG.md) records what has shipped.

## Near term

- **Live provider testing.** The provider adapters follow each vendor's documentation and run against fake responses in the tests. They have not been run end to end against the live services. Doing that, and fixing what it turns up, is what moves the package out of alpha.
- **PyPI release.** Publish `mentionscope` so that `pip install mentionscope` and `uvx mentionscope mcp` work without a git URL. The release workflow with trusted publishing is ready; the PyPI side has to be set up first.
- **Official MCP Registry listing.** The registry needs the package on PyPI. `server.json` and the publish workflow are in the repository.
- **A real-world before/after case study.** A site measured, fixed and measured again, with the questions, the models, the repeat counts, the intervals and the verdict published, including the case where the result is "within noise".
- **More question languages.** The question builder writes English and Turkish today. Brand matching already works for any script.
- **Cursor plugin manifest**, so Cursor can install the skill and the MCP server as one plugin.
- **GitHub Marketplace listing for the Action** once there is a tagged release to point it at. The `action.yml` already carries its branding.

Want something on this list sooner, or something that is missing? Say so in [GitHub Discussions](https://github.com/Esspry-LLC/mentionscope/discussions).
