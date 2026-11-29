import pickle

with open("word_trie.pkl", "rb") as f:
    data = pickle.load(f)

print(type(data))  # 查看資料型態
print(data)        # 印出內容
