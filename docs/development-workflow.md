# Development Workflow

The project uses small, verified milestones. After completing a coherent milestone:

1. Run the checks that cover the changed behavior.
2. Stage only files belonging to that milestone.
3. Commit with a focused message.
4. Leave unrelated user changes unstaged.

To enable the repository hook once in a local checkout, run:

    git config core.hooksPath .githooks

The hook runs Python compilation, JavaScript syntax validation, and the application test suite before every commit. It does not create commits automatically.
