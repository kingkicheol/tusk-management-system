// Map targets remain clickable while composing Pick/Drop.
document.addEventListener('pointerdown',event=>{
  const panel=$('task-panel');
  if(panel.hidden||taskSending||panel.contains(event.target))return;
  if(event.target.closest('.point, .map-area[role="button"], .target-search-results'))return;
  closeTaskPanel();
});
const taskListDialog=$('task-list-dialog');
taskListDialog.addEventListener('click',event=>{
  if(event.target!==taskListDialog||taskListCancelId!==null||(typeof taskEditSending!=='undefined'&&taskEditSending))return;
  const bounds=taskListDialog.getBoundingClientRect();
  if(event.clientX<bounds.left||event.clientX>bounds.right||event.clientY<bounds.top||event.clientY>bounds.bottom)taskListDialog.close();
});
taskListDialog.addEventListener('cancel',event=>{if(taskListCancelId!==null||(typeof taskEditSending!=='undefined'&&taskEditSending))event.preventDefault();});
