# Search strategies

A **strategy** decides which candidates a study evaluates. It only proposes: k4opt evaluates each
proposal the same way, whatever proposed it, and the results do not depend on the strategy except
through which candidates were tried.

| Strategy | Use it when |
| --- | --- |
| `grid` | you want a curve, a comparison of chosen designs, or a reference; few parameters with a few values each |
| `optuna` (default) | each candidate is expensive and you want the optimizer to concentrate where results are good; continuous ranges, several objectives |
| your own | you want another algorithm or rule ([Write a search strategy](../guides/custom-strategy.md)) |

**Optuna** uses the Tree-structured Parzen Estimator (TPE): after 10 random candidates it models
which regions gave good results and proposes from there. With several objectives it spreads its
proposals along the Pareto front. It avoids regions whose candidates fail, are invalid or violate a
constraint. It needs a `trials` budget; tens of trials is typical for one or two parameters.

If every parameter has a finite number of values, Optuna proposes each combination at most once,
and the study ends when all were tried. The `values` of a number are searched in order, so a good
result at 5 mm also speaks for the values next to it; the choices of a categorical parameter have
no order.

**Two seeds, two roles.** The strategy's `seed` decides which candidates are proposed; the study's
`seed` decides which events they are evaluated on. Changing the strategy never changes the
events.

**Workers and reproducibility.** A grid proposes the same candidates however many trials run at
once. Optuna with one worker proposes the same candidates for the same seed, also if the study is
stopped and resumed. With several workers it proposes from whatever has ended when it is asked, so
two runs with the same seed can take different paths.

**Nested studies** give each level its own strategy, for example Optuna for the geometry and a
grid for a reconstruction threshold. See [Nested optimization](../guides/nested-optimization.md).
