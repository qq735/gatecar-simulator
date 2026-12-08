# 一起修改仿真

有仓库写权限的队员可以在同一个仓库里各自推送工作分支。没有写权限时，可以 Fork 后推到自己的仓库，再向本仓库的 `main` 提 Pull Request。

## 邀请队友

仓库所有者进入 GitHub 的 **Settings → Collaborators → Add people**，填写队友的 GitHub 用户名并确认。队友接受邀请后即可向仓库推送分支。

每次从最新 `main` 建自己的分支。下例用于修改三轮仿真的视觉算法，分支名可以换成自己的任务名。

```sh
git clone https://github.com/qq735/gatecar-simulator.git
cd gatecar-simulator
git switch main
git pull --ff-only
git switch -c vision/line-detection
```

修改后提交实际改动的文件，再推送分支。

```sh
git add threewheel/examples/workspace/vision.c
git commit -m "Improve white line detection"
git push -u origin vision/line-detection
```

到 GitHub 点 **Compare & pull request**，目标选 `main`。写清修改内容、复现方式和验证结果，请队友看过后再合并。合并后，其他队友在自己的 `main` 上执行 `git pull --ff-only`。

## 本地验证

- 三轮版从 `threewheel/` 启动，测试用 `python -m unittest discover -v`。见 [三轮版开发说明](threewheel/CONTRIBUTING.md)。
- 原多电磁门版从仓库根目录启动，测试用 `python -m unittest discover -s tests -v`。
- 发车画面和行驶记录存在各自电脑的 `threewheel/build/replays/`，默认由 Git 忽略。

网页编辑器的草稿保存在浏览器。团队共享控制算法时，把源码保存到对应的 `.c`、`.cpp` 或头文件，再按上面的流程提交。
