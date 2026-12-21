# =============================================================================
# AirBeats — KNN note gate
# gesture_recognition/note_knn.py
#
# Problem: the bend threshold alone cannot tell a deliberate finger press
# from (a) a neighbour finger that is dragged along when you bend another one
# (mechanical crosstalk) or (b) a relaxed hand whose fingers curl a little.
# Both cross NOTE_ON_THRESHOLD and play a wrong note.
#
# Solution: k-nearest neighbours on the 4-finger bend vector.
#   Training : the user holds labelled poses for ~2 s each ("bend finger 2
#              only", "relaxed hand", "fist", ...). Every packet becomes one
#              point x = [bend1, bend2, bend3, bend4] with a label
#              y = [play1, play2, play3, play4] (0/1 per finger).
#   Predict  : for a new x, find the k closest training points (Euclidean
#              distance) and, per finger, take the distance-weighted share of
#              neighbours labelled "play". That share is P(play) in 0..1.
#   Gate     : a note may start only if the threshold says ON *and*
#              P(play) >= KNN_PLAY_PROBABILITY.
#
# Because the whole hand shape is the input, "finger 3 at 40 % while finger 2
# is at 90 %" is recognised as crosstalk if that is what the user showed
# during training, while "finger 3 at 40 % alone" is a real press.
#
# Pure numpy: ~1000 training points x 4 features costs well under 1 ms per
# packet. Training is instant (KNN just stores the points).
# =============================================================================

import os

import numpy as np

import config

# (instruction, label) for the training wizard, in order.
TRAINING_POSES = [
    ("Relax your hand naturally (do NOT play)",      [0, 0, 0, 0]),
    ("Hold all fingers straight",                    [0, 0, 0, 0]),
    ("Bend finger 1 only, as if playing it",         [1, 0, 0, 0]),
    ("Bend finger 2 only, as if playing it",         [0, 1, 0, 0]),
    ("Bend finger 3 only, as if playing it",         [0, 0, 1, 0]),
    ("Bend finger 4 only, as if playing it",         [0, 0, 0, 1]),
    ("Bend fingers 1 and 2 together",                [1, 1, 0, 0]),
    ("Bend fingers 2 and 3 together",                [0, 1, 1, 0]),
    ("Bend fingers 3 and 4 together",                [0, 0, 1, 1]),
    ("Make a fist (all four play)",                  [1, 1, 1, 1]),
]


class NoteKNN:
    def __init__(self, k: int = None):
        self.k = int(k or config.KNN_K)
        self.X = np.zeros((0, 4))
        self.Y = np.zeros((0, 4))
        self.pose = np.zeros(0, dtype=int)   # which training pose each row is

    # -------------------------------------------------------------------------
    @property
    def trained(self) -> bool:
        return len(self.X) >= self.k

    def fit(self, X, Y, pose=None):
        self.X = np.asarray(X, dtype=float).reshape(-1, 4)
        self.Y = np.asarray(Y, dtype=float).reshape(-1, 4)
        self.pose = (np.asarray(pose, dtype=int) if pose is not None
                     else np.zeros(len(self.X), dtype=int))

    def predict_proba(self, x) -> np.ndarray:
        """P(play) for each of the 4 fingers, given one bend vector."""
        return self._predict(self.X, self.Y, np.asarray(x, dtype=float)[:4])

    def _predict(self, X, Y, x) -> np.ndarray:
        d = np.sqrt(((X - x) ** 2).sum(axis=1))
        k = min(self.k, len(d))
        idx = np.argpartition(d, k - 1)[:k]
        w = 1.0 / (d[idx] + 1e-3)            # closer neighbours count more
        return (Y[idx] * w[:, None]).sum(axis=0) / w.sum()

    # -------------------------------------------------------------------------
    def cross_validate(self, folds: int = 5) -> dict:
        """
        Blocked k-fold accuracy. Each pose's points are cut into `folds`
        consecutive time blocks; fold j tests block j of EVERY pose against a
        model trained on the other blocks. Consecutive packets are nearly
        identical, so a random split would be far too optimistic, while
        leaving a whole pose out would be unfair (no example of it left).
        Returns {"accuracy": overall, "per_finger": [4 values]}.
        """
        if not self.trained:
            return {"accuracy": float("nan"), "per_finger": [float("nan")] * 4}
        block = np.zeros(len(self.X), dtype=int)
        for p in np.unique(self.pose):
            idx = np.flatnonzero(self.pose == p)
            block[idx] = np.arange(len(idx)) * folds // len(idx)
        correct = np.zeros(4)
        for j in range(folds):
            test = block == j
            Xtr, Ytr = self.X[~test], self.Y[~test]
            for x, y in zip(self.X[test], self.Y[test]):
                pred = self._predict(Xtr, Ytr, x) >= config.KNN_PLAY_PROBABILITY
                correct += (pred == (y >= 0.5))
        per = correct / len(self.X)
        return {"accuracy": float(per.mean()), "per_finger": per.tolist()}

    # -------------------------------------------------------------------------
    def save(self, path: str = None):
        path = path or config.KNN_TRAINING_FILE
        np.savez(path, X=self.X, Y=self.Y, pose=self.pose, k=self.k)
        print(f"[KNN] Saved {len(self.X)} training points to {path}")

    def load(self, path: str = None) -> bool:
        path = path or config.KNN_TRAINING_FILE
        if not os.path.exists(path):
            return False
        d = np.load(path)
        self.fit(d["X"], d["Y"], d["pose"])
        print(f"[KNN] Loaded {len(self.X)} training points (k={self.k})")
        return True
