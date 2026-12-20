# Method card: evaluating a model or forecast

Short rules of thumb. Each line points to the official documentation it comes from; check the
installed version with lookup_python_api when unsure.

1. A model or forecast must come with evidence of how accurate it is, measured on data it was
   not fitted on (a held-out test set or cross-validation). A p-value says a variable matters,
   not how well the model predicts.
2. Regression: report R² and an error in the target's units (RMSE or MAE; MSE is RMSE squared).
   R² can be negative: worse than always predicting the mean. (scikit-learn: sklearn.metrics.r2_score,
   mean_squared_error, root_mean_squared_error, mean_absolute_error)
3. Classification: accuracy plus F1 (and ROC AUC for scores); give the class balance.
   (scikit-learn: User Guide 3.4 "Metrics and scoring")
4. Time series: split by time, never shuffle. Train on the earlier part, test on the latest
   periods, or use rolling splits. (scikit-learn: sklearn.model_selection.TimeSeriesSplit)
5. Split first, then preprocess: fit scalers, encoders and feature selection on the training
   part only. (scikit-learn: "Common pitfalls and recommended practices", data leakage)
6. Comparing models: same test data, same metrics, side by side in one table.
7. Tree models (decision tree, random forest, gradient boosting) cannot extrapolate: predictions
   stay within the range seen in training. Forecasting a trend beyond the last period with t
   as the only feature gives roughly the recent level; use lags, seasonality or a trend model.
8. Random methods: fix and report the random seed (random_state).
9. statsmodels OLS results already hold rsquared, rsquared_adj, mse_resid, pvalues and
   conf_int(); summary() prints them. (statsmodels: OLSResults)
10. Small data (dozens of rows): prefer cross-validation or a short test window, and say the
    uncertainty is large.
