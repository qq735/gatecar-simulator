export function mount(ctx) {
  const title = document.createElement('h2'); title.textContent = '运行控制';
  const countLabel = document.createElement('label'); countLabel.textContent = '批量步数';
  const ticks = document.createElement('input'); ticks.type = 'number'; ticks.min = '1'; ticks.max = '100000'; ticks.value = '20'; ticks.setAttribute('aria-label', '批量步数'); countLabel.append(ticks);
  const commandLabel = document.createElement('label'); commandLabel.textContent = '控制指令 JSON'; commandLabel.htmlFor = 'gatecar-command';
  const command = document.createElement('textarea'); command.id = 'gatecar-command'; command.value = 'null'; command.setAttribute('aria-label', '控制指令 JSON');
  const hint = document.createElement('small'); hint.textContent = '保留 null 使用引擎配置的控制模式；输入 JSON 对象可发送显式控制指令。';
  const nav = document.createElement('nav'); nav.setAttribute('aria-label', '仿真运行操作');
  const output = document.createElement('output'); output.setAttribute('aria-live', 'polite');
  const actions = [
    ['运行', 'run', () => ({ticks: Number(ticks.value), command: JSON.parse(command.value)})],
    ['暂停', 'pause', () => ({})],
    ['单步', 'step', () => ({command: JSON.parse(command.value)})],
    ['复位', 'reset', () => ({})]
  ];
  for (const [title, name, payload] of actions) {
    const button = document.createElement('button'); button.type = 'button'; button.textContent = title;
    ctx.listen(button, 'click', async () => {
      button.disabled = true;
      try {
        output.textContent = '';
        await ctx.command(name, payload());
      } catch (error) { if (error.name !== 'AbortError') output.textContent = error.message; }
      finally { button.disabled = false; }
    });
    nav.append(button);
  }
  ctx.element.append(title, countLabel, nav, commandLabel, hint, command, output);
}
