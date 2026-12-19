# City Hotel Booking Demand (H2): Regression, Classification and Clustering

**CSE382 – Introduction to Machine Learning · End-to-end project**

An end-to-end machine learning system on the City Hotel (H2) booking dataset (Hotel Booking Demand, 79,330 bookings, 31 source variables). It covers three tasks, a leakage audit, hyperparameter tuning, saved inference artifacts and a Streamlit application with live prediction.

| Task | Target | Final model | Evaluation result |
|---|---|---|---|
| Regression | `ADR` (average daily rate, price per night) | XGBoost (chosen by a stated rule) | RMSE 13.94 · MAE 7.69 · R² 0.878 |
| Classification | `IsCanceled` | XGBoost (chosen by a stated rule) | F1 0.618 · recall 0.775 · precision 0.513 · ROC-AUC 0.798 |
| Clustering | none (booking segments) | K-Means, k = 2 | silhouette 0.669 (internal, 5,000-booking pool) |

- **GitHub:** https://github.com/StockYoussef/cse382-hotel-booking-ml


---

## Team contributions

| Contributor (GitHub or commit author) | Work recorded in the repository |
|---|---|
| Youssef Aboughanima (StockYoussef) | Project setup, data loading, EDA, cleaning, shared preprocessing, initial clustering analysis and regression trees |
| Omar Sherif Abdelhalim Ahmed Elmaghrabi (maaroosherif-hub / Omarelmaghrabi) | Regression baseline and CLI, classifier tuning, evaluation and diagnostic plots |
| meletreby2015-spec | Ridge and XGBoost regression, feature ablation, tuning and PCA experiments |
| mhefnyyy | Classification models, dimensionality reduction, Streamlit application and live inference |
| Mohamed Taher (Moee189) | Four clustering models, parameter searches, matched comparison, dashboard integration, leakage audit and [Milestone 2 clustering report](reports/milestone2_clustering.md) |

## Table of contents
1. [Quick start](#quick-start)
2. [How the system works](#how-the-system-works)
3. [Running each part](#running-each-part)
4. [The Streamlit application](#the-streamlit-application)
5. [Methodology](#methodology)
6. [Results](#results)
7. [Project structure](#project-structure)
8. [Reproducibility](#reproducibility)
9. [Limitations](#limitations)

---

## Quick start

Requires Python 3.10 or newer. Commands are for Windows PowerShell; on macOS/Linux activate the environment with `source .venv/bin/activate` and use `curl` instead of `curl.exe`.

```powershell
git clone https://github.com/StockYoussef/cse382-hotel-booking-ml.git
cd cse382-hotel-booking-ml
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Download the dataset into `data/`:

```powershell
curl.exe -L -o data/H2.csv https://raw.githubusercontent.com/afaq-ahmad/Hotel-booking-demand-Case-Study/master/H2.csv
```

Start the app:

```powershell
python -m streamlit run app.py
```

(or double-click `run_app.bat` on Windows). On the **first run** the sidebar reports that no saved models exist. Open **Models and training** and click **Train final models** (about one minute), or run `python -m src.inference.build`. This trains the final models once and saves them to `artifacts/`; afterwards the app only loads them.

> Trained models are intentionally **not** committed and **not** part of the submitted ZIP (project requirement). Any fresh copy rebuilds them with the step above.

On macOS, if XGBoost reports a missing `libomp.dylib`, launch with:

```sh
DYLD_LIBRARY_PATH="$(python -c 'import pathlib, sklearn; print(pathlib.Path(sklearn.__file__).parent / ".dylibs")')" python -m streamlit run app.py
```

---

## How the system works

```mermaid
flowchart LR
    A[data/H2.csv] --> B[clean_data]
    B --> C[get_xy<br/>features + leakage drops]
    C --> D[split_data<br/>80/20, seed 42]
    D --> E[Train rows<br/>5-fold CV, tuning, PCA/LDA]
    D --> F[Test rows<br/>locked until the end]
    E --> G[outputs/*<br/>CSV, PNG, JSON]
    E --> H[select_classifier<br/>CV results only]
    H --> I[build.py<br/>train final, score test once]
    F --> I
    I --> J[artifacts/*.joblib]
    I --> K[outputs/final/*]
    G --> L[app.py]
    J --> L
    K --> L
```

The backend and the app are linked by files, not by shared logic:

- **Result files** (`outputs/`): the scripts write tables, charts and JSON; the app pages read and display them.
- **Saved pipelines** (`artifacts/`): `src/inference/build.py` saves each final model **together with its fitted preprocessing** using `joblib`; the **Live prediction** page loads them and calls `predict`. The app never retrains when it starts.
- The buttons in the app call the same functions as the command line, so the app and the terminal produce identical files.

---

## Running each part

Run all commands from the repository root with the virtual environment active.

### Exploratory data analysis
```powershell
python main.py analyze          # same as: python -m src.data.eda
```
Prints data summaries and saves figures to `outputs/eda/`.

### Regression (ADR)
```powershell
python main.py train --task regression                 # untuned baselines: mean predictor, Linear Regression
python -m src.regression.model_comparison              # baseline vs tuned: Linear/Ridge, Decision Tree, XGBoost (grid / random search)
python -m src.regression.random_forest                 # Random Forest baseline
python -m src.tuning.tune_random_forest                # Random Forest tuning (RandomizedSearchCV)
python -m src.regression.xgboost_tuning                # extended XGBoost search with Optuna
python -m src.regression.xgboost_final                 # final XGBoost: fit, test scores and training time
python -m src.regression.ridge_final                   # engineered-feature Ridge (kept for comparison)
python -m src.regression.ridge_pca                     # PCA experiment, Ridge
python -m src.regression.xgboost_pca                   # PCA experiment, XGBoost
```
Results are written to `outputs/regression/`: `baseline_cv_results.csv`, `model_comparison.csv` (every model, baseline and tuned, with MAE, RMSE, R², fold standard deviation, training scores and CV time), `best_params_regression.json`, `rf_baseline_cv_results.csv`, `rf_tuned_cv_results.csv`. `model_comparison` takes several minutes (Random Forest search is the slowest part).

### Classification (IsCanceled)
```powershell
python main.py train --task classification                 # baselines, 5-fold stratified CV
python main.py tune  --task classification                 # GridSearchCV for all six models
python main.py tune  --task classification --models decision_tree   # or a single model
python -m src.classification.wider_search --model xgboost --method optuna --trials 40         # wider search
python -m src.classification.wider_search --model random_forest --method random --trials 40   # wider search
python -m src.classification.pca_lda                       # PCA and LDA experiment
python -m src.classification.country_check                 # leakage check for the Country column
```
Results are written to `outputs/classification/`: `baseline_cv_results.csv`, `tuning_results.csv`, `best_params.json`, `tuning_<model>_all.csv` (every combination tried), `xgb_search_<method>.csv`, `rf_search_random.csv`, `pca_lda_results.csv`, `pca_explained_variance.png`.

### Clustering
```powershell
python -m src.clustering.kmeans
python -m src.clustering.agglomerative
python -m src.clustering.dbscan
python -m src.clustering.gmm
python -m src.clustering.comparison
```
The first four each fit a baseline, search for optimized settings and write a `best_config.json`; run the comparison last because it reads all four files. Alternatively use the app: **Clustering → Run analysis → Run all four models**.

The analysis uses 15 attributes of historical bookings. K-Means and GMM fit all 53,043 cleaned bookings; Agglomerative and DBSCAN fit a fixed 8,000-row sample to limit memory use. PCA gives a two-dimensional view of clusters fitted in the 29-feature space.

| File under `outputs/clustering/comparison/` | How to use it |
|---|---|
| `comparison.csv`, `comparison.png` | Baseline vs optimized scores. The evaluation pool has 5,000 bookings; check coverage because DBSCAN excludes noise. |
| `matched_optimized.csv` | All four optimized models on the same assigned bookings. K-Means led all three internal metrics on 4,950 bookings. |
| `matched_all.csv` | Subset assigned by all eight fits; some scores are undefined because only one cluster remains. |

See the [clustering leakage audit](reports/clustering_leakage_audit.md) for feature timing, sampling limitations and the effect of guest history on the segments.

### Final models and evaluation
```powershell
python -m src.inference.build
```
Trains the final regression, classification and clustering models, picks the deployed classifier with the selection rule, scores every tuned classifier **once** on the test set, and writes:

- `artifacts/regression.joblib`, `classification.joblib`, `clustering.joblib`, `metadata.json` (git-ignored)
- `outputs/final/classification_test_results.csv`, `confusion_<model>.png`, `regression_test_results.csv`, `regression_test_predictions.png`

```powershell
python -m src.evaluation.evaluate
```
Writes the extra classification evaluation to `outputs/evaluation/`: ROC curves, precision-recall curve (from CV predictions), classification reports, CV vs test F1, feature importance and the search comparison.

---

## The Streamlit application

| Page | What it does |
|------|--------------|
| **Overview and EDA** | Dataset information, column summary, cleaning steps, charts, saved EDA figures, leakage audit. |
| **Regression · ADR** | Baseline results, tuning, final model and its test-set scores. |
| **Classification · IsCanceled** | Four tabs: *Baseline vs tuned* (every model), *Tuning explorer* (search space, best combination, every combination tried), *PCA and LDA*, *Selected model and test* (selection rule, test metrics, confusion matrices). |
| **Clustering** | K-Means, Agglomerative, DBSCAN and GMM, baseline and optimized, with profiles, plots and a downloadable comparison. |
| **Live prediction** | Enter a booking and get the predicted price (ADR), the cancellation probability and the customer segment, using the saved pipelines. A booking needs at least one adult and one night. |
| **Models and training** | Artifact status, **Train final models**, and buttons to re-run the baselines, tuning, PCA/LDA and clustering. |

`app_simple.py` is a shorter version of the same application (7 pages) that uses the same saved models; `app.py` is the main one.

Live prediction flow: form → one-row table with the dataset's column names → `add_features` (same function as in training) → XGBoost predicts ADR (or the typed price is used) → the XGBoost pipeline returns P(cancel), compared with the 0.5 threshold → K-Means assigns a segment.

---

## Methodology

**Data and cleaning.** 79,330 raw rows → 53,043 after removing bookings with no guests or zero nights and exact duplicates (so identical rows cannot appear in both train and test). Cancellation rate 30.2%.

**Leakage audit (all three tasks).** The prediction point is *right after the booking is confirmed*. Only information known then may be used.

| Column | Decision | Reason |
|---|---|---|
| `ReservationStatus`, `ReservationStatusDate` | dropped everywhere | the final outcome itself |
| `AssignedRoomType` | dropped everywhere | decided at check-in; tied to the price actually charged |
| `BookingChanges` | dropped everywhere | final count only known later |
| `RequiredCarParkingSpaces`, `TotalOfSpecialRequests` | dropped everywhere | usually added after booking |
| `IsCanceled` | target for classification; removed from regression and clustering | the outcome of the booking |
| `ADR` | target for regression; an input for classification | the price is known when the booking is made. Checked: classification F1 is 0.606 with it and 0.602 without (HistGradientBoosting), so it is not a leak |
| `Country` | dropped for classification only | nationality is often corrected at check-in, which canceled bookings never reach. Checked: F1 fell from 0.433 to 0.348 (Logistic Regression) and from 0.561 to 0.494 (Decision Tree) when kept versus dropped, so keeping it inflated the score. Kept for regression, where the risk is small |
| `Company` | replaced by the flag `HasCompany` | 95% empty |
| `TotalNights`, `TotalGuests`, `HasCompany` | engineered from booking-time fields only | |

Pipeline controls: duplicates are removed before the split; imputer, scaler and encoder are fitted inside each CV fold; the target filter is a fixed rule; the test set is scored once and never used to choose anything. Clustering uses 15 attributes with no outcome and no leaky column (see the [clustering leakage audit](reports/clustering_leakage_audit.md)). Classification uses 25 features (17 numeric, 8 categorical), which become 66 columns after encoding.

**Preprocessing.** Median imputation and `StandardScaler` for numbers; one-hot encoding (`min_frequency=0.01`, unseen categories handled) for text. The preprocessor sits **inside** the scikit-learn `Pipeline`, so in every CV fold it is fitted on that fold's training part only.

**Validation protocol (identical for all models).**
1. One 80/20 split, seed 42 (stratified for classification): 42,434 train / 10,609 test rows.
2. 5-fold `StratifiedKFold` (shuffled, seed 42) on the **training rows only** for baselines, tuning and PCA/LDA.
3. The test set is scored **once**, after the model has been chosen, and never used to tune or select.

**Regression (ADR).** Same cleaning and split as classification (not stratified). A fixed target filter removes bookings with ADR = 0 (free stays) and ADR > 500 (extreme outliers): 52,319 rows, 41,855 train / 10,464 test. Four models, each with an untuned baseline and a tuned version, compared with 5-fold `KFold` CV on the training rows (MAE, RMSE, R²):

| Model | Baseline MAE / RMSE / R² | Tuned MAE / RMSE / R² | Search |
|---|---|---|---|
| Linear → Ridge | 14.87 / 21.01 / 0.716 | 14.87 / 21.01 / 0.716 | grid on alpha (best 0.1) |
| Decision Tree | 10.83 / 20.83 / 0.720 | 11.06 / 18.22 / 0.786 | grid on depth, leaf size |
| Random Forest | 8.55 / 15.24 / 0.850 | 8.90 / 15.08 / 0.853 | random search, 20 trials |
| XGBoost | 9.59 / 15.28 / 0.850 | **8.01 / 14.09 / 0.872** | random search, 20 trials |

Source: `outputs/regression/model_comparison.csv`. Searches optimised RMSE, which is why a tuned model's MAE can be slightly worse than its baseline. Ridge gains nothing from regularisation, so its limit is being linear. A further Optuna search over more XGBoost settings (gamma, lambda, alpha, column sampling) gave the final parameters in `src/regression/xgboost_final.py`. PCA experiments for Ridge and XGBoost are in `ridge_pca.py` and `xgboost_pca.py`.

**Selection rule for the deployed regressor:** the tuned model with the lowest mean CV RMSE, chosen from CV results only and then scored once on the test set. XGBoost wins (14.09, against 15.08 for Random Forest, 18.22 for Decision Tree and 21.01 for Ridge).

**Classification models.** Logistic Regression, Decision Tree, HistGradientBoosting, Random Forest, XGBoost and KNN, plus a dummy (most-frequent) floor. Each has an untuned baseline and a `GridSearchCV` search refit on **F1**. F1 is the selection metric because only 30% of bookings cancel, so accuracy would reward always predicting "stays" (69.8%). Accuracy, precision, recall, F1, ROC-AUC and the confusion matrix are all reported. Additional search methods (a second grid, `RandomizedSearchCV`, Optuna) were tried for Logistic Regression, Decision Tree and HistGradientBoosting and stayed within about ±0.005 F1 (fold noise), and wider searches for Random Forest (`RandomizedSearchCV`) and XGBoost (`RandomizedSearchCV` and Optuna) gained at most 0.004 F1, so tuning has plateaued; the limit is the information in the leakage-safe features.

**PCA and LDA.** PCA (95% of variance = 25 of 66 columns) and LDA (1 component) were tested inside the pipeline for Logistic Regression, Decision Tree and HistGradientBoosting. The original features scored higher for all three, so they are used in the final model.

**Selection rule for the deployed classifier** (`src/inference/selection.py`, reads CV results only):
1. Highest mean CV F1; models within **0.005** of the best count as a tie.
2. Tie-break: highest CV ROC-AUC (3 decimals).
3. Tie-break: smallest gap between training F1 and CV F1 (least overfitting).

Random Forest, XGBoost and HistGradientBoosting tie on F1; Random Forest and XGBoost also tie on ROC-AUC (0.787); XGBoost overfits less (gap 0.051 vs 0.120), so it is deployed.

---

## Results

### Classification: tuning (5-fold CV on training rows)

| Model | Baseline F1 | Tuned F1 | Tuned ROC-AUC | Best settings |
|---|---|---|---|---|
| Logistic Regression | 0.348 | 0.574 | 0.745 | C=1, L2, balanced |
| Decision Tree | 0.494 | 0.593 | 0.754 | depth 8, leaf 1, gini, balanced |
| HistGradientBoosting | 0.442 | 0.606 | 0.782 | lr 0.1, 31 leaves, leaf 20, balanced |
| Random Forest | 0.507 | 0.608 | 0.787 | 400 trees, depth 20, leaf 1, balanced |
| XGBoost | 0.477 | 0.607 | 0.787 | 400 trees, lr 0.05, depth 6, subsample 0.8, scale_pos_weight 2.3 |
| KNN | 0.462 | 0.477 | 0.707 | k=5, distance weights, Euclidean |

F1 varies by about ±0.005 between folds, so differences among the top three models are not meaningful.

### Classification: final test set (10,609 bookings, scored once)

| Model | TN | FP | FN | TP | Recall | Precision | F1 | ROC-AUC |
|---|---|---|---|---|---|---|---|---|
| **XGBoost (deployed)** | 5046 | 2358 | 720 | 2485 | 0.775 | 0.513 | **0.618** | 0.798 |
| Random Forest | 5030 | 2374 | 712 | 2493 | 0.778 | 0.512 | 0.618 | 0.799 |
| HistGradientBoosting | 5010 | 2394 | 734 | 2471 | 0.771 | 0.508 | 0.612 | 0.790 |
| Decision Tree | 4807 | 2597 | 688 | 2517 | 0.785 | 0.492 | 0.605 | 0.768 |
| Logistic Regression | 4556 | 2848 | 718 | 2487 | 0.776 | 0.466 | 0.582 | 0.752 |
| KNN | 6110 | 1294 | 1775 | 1430 | 0.446 | 0.525 | 0.482 | 0.712 |

The full tables and confusion-matrix images are in `outputs/final/`. Values may differ in the third decimal on other library versions.

### Regression: final test set (10,464 bookings, scored once)

| Model | MAE | RMSE | R² | Training time |
|---|---|---|---|---|
| **XGBoost (deployed)** | **7.69** | **13.94** | **0.878** | about 15 s |

Final XGBoost settings: 700 trees, learning rate 0.060, depth 10, min_child_weight 1, gamma 2.93, lambda 5, alpha 3.39, subsample 0.81, colsample_bytree 0.75 (`src/regression/xgboost_final.py`). Train R² is much higher than CV R² (it overfits), but its CV score is still the best of the four models. Predicting the training mean gives RMSE 39.4, so the model cuts the error by about two thirds. Values may differ in the third decimal on other library versions. Files: `outputs/final/regression_test_results.csv`, `regression_test_predictions.png`.

### Clustering
K-Means (k = 2) scored 0.6695 on silhouette across the 5,000-booking pool. DBSCAN flagged 50 of those bookings as noise. On the [4,950 bookings assigned by all optimized models](outputs/clustering/comparison/matched_optimized.csv), silhouette was 0.6459 for K-Means, 0.6398 for Ward and DBSCAN, and 0.5479 for GMM. K-Means also led on Davies–Bouldin and Calinski–Harabasz. The [clustering report](reports/milestone2_clustering.md) ([PDF](reports/CSE382_Clustering_Report.pdf)) explains why repeat-guest history matters for interpreting this split.

---

## Project structure

```
├── README.md
├── requirements.txt
├── main.py                    CLI: analyze, train, tune
├── app.py                     Streamlit application (main)
├── app_simple.py              shorter version of the app
├── run_app.bat                Windows launcher for the app
├── data/                      H2.csv (download, not committed)
├── src/
│   ├── data/                  loading and EDA
│   ├── preprocessing/         cleaning and the preprocessing pipeline / split
│   ├── features/              feature engineering, leakage-based column drops
│   ├── regression/            regression baselines, comparison, Ridge, XGBoost, Random Forest
│   ├── classification/        baseline, tuning, PCA/LDA, Country leakage check
│   ├── clustering/            K-Means, Agglomerative, DBSCAN, GMM, comparison
│   ├── tuning/                regression tuning scripts
│   ├── evaluation/            extra evaluation charts and tables
│   └── inference/             settings, selection rule, build, predict, segment names
├── artifacts/                 saved models (generated, not committed)
├── outputs/                   figures and result tables (eda, regression, classification, clustering, final)
└── reports/                   milestone reports and leakage audits
```

---

## Reproducibility

- Random seed fixed: `SEED = 42` in `src/features/features.py`, used for the split, the CV folds and every model.
- Preprocessing is fitted on training data only (inside the pipeline).
- `requirements.txt` lists the dependencies without version pins. The classification and application results in this README were produced with Python 3.14, scikit-learn 1.9, pandas 3.1, NumPy 2.5 and XGBoost 3.4; the clustering run used NumPy 2.0.2, SciPy 1.13.1, scikit-learn 1.6.1, pandas 2.3.3, Matplotlib 3.9.4 and Streamlit 1.50.0. The versions used to build the saved models are recorded in `artifacts/metadata.json`.
- Different library versions can change results in the third decimal (for example Random Forest CV F1 0.605 vs 0.608 on two machines); conclusions are unaffected.
- Saved models can break across scikit-learn versions, so they are rebuilt with one command instead of being shipped. After pulling new code, rebuild with `python -m src.inference.build`; an old `artifacts/` folder no longer matches the code and Live prediction fails with a "columns are missing" error.

---

## Limitations

- The classifiers reach F1 ≈ 0.61; the top three models are within fold noise of each other. The limit comes from the 25 features available at booking time, and no leaky column was added to raise the score.
- Predicted cancellation probabilities are risk scores (class weighting pushes them up), not calibrated frequencies.
- The data covers one hotel and a limited period; some patterns rest on small groups (for example, only 845 bookings have a non-refundable deposit, and 97% of them were canceled).
- Live prediction is reliable for realistic bookings similar to the training data (at least one adult, at least one night, arrival in 2015-2017). The arrival date can be set from May 2010, but years outside the training period are extrapolated and give unreliable prices.
- The regression model overfits (train R² well above CV R²); it is chosen because its CV error is still the lowest of the four models. Prices above about 250 are the hardest to predict.
- Agglomerative clustering and DBSCAN cannot assign new bookings, so the live segment uses K-Means.
- Clustering scores are internal measures of separation within the cohort, not validation against true labels.


## Phase 2 — Member 1 protocol/server update

See [wire-format amendment and Mini-RFC section 4](docs/member1-rfc-section4.md).
All clients and the server must use the updated body formats together. The 16-byte
header and message type codes are unchanged. Explicit session and readiness checks
now precede command issuance and execution. Missing confirmations are separated
from explicitly reported late drops. The RWO filter is unchanged; Member 3’s dedicated scheduler provides monotonic deadlines and offset snapshots. The baseline runner and analysis script remain in use. The client defaults to a full filter window (8 samples), with an explicit --min-sync-samples override.

Validation:
```bash
python -m unittest discover -s tests -v
python run_baseline.py --clients 4 --commands 50 --repeat 5 --lead-ms 500 --tolerance-ms 5
```

On a Linux machine with tcpdump installed and capture permissions, add
`--pcap --capture-if lo` to the baseline command. Ensure real capture files are
present and nonempty (the runner silently skips capture if tcpdump is absent).
Keep the failing and passing runs; do not replace failed measurement evidence.
