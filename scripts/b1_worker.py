"""Trusted fixture only. No user-supplied or model-generated programs."""
import pandas as pd
from sklearn.tree import DecisionTreeClassifier


if __name__ == "__main__":
    train = pd.read_csv("train.csv")
    test = pd.read_csv("test.csv")
    tree = DecisionTreeClassifier(max_depth=1, random_state=120)
    tree.fit(train[["signal"]], train.Transported)
    test["Transported"] = tree.predict(test[["signal"]])
    test[["PassengerId", "Transported"]].to_csv("../submission.csv", index=False, mode="x")
