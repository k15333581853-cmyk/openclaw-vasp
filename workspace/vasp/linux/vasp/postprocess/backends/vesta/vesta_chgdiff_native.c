/* Native File -> Export Raster Image for a per-call VESTA density style. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
typedef struct List {void *data;struct List *next,*prev;} List;
static int started;
static void *raster,*spin,*ok,*zoom_in,*zoom_out;
static void *fn(const char*n){return dlsym(RTLD_DEFAULT,n);}
static const char *type(void*w){const char*(*f)(void*)=fn("g_type_name_from_instance");return f(w);}
static void scan(void*w,void*d){
 const char*t=type(w),*label=NULL;
 if(strstr(t,"Button")){char*(*tip)(void*)=fn("gtk_widget_get_tooltip_text");char*q=tip?tip(w):NULL;if(q){if(!strcmp(q,"Zoom in"))zoom_in=w;if(!strcmp(q,"Zoom out"))zoom_out=w;fprintf(stderr,"CHGDIFF_TOOLTIP %s\n",q);void(*release)(void*)=fn("g_free");release(q);}}
 if(strstr(t,"MenuItem")){const char*(*f)(void*)=fn("gtk_menu_item_get_label");label=f(w);if(label&&strstr(label,"Raster Image"))raster=w;void*(*sub)(void*)=fn("gtk_menu_item_get_submenu");void*q=sub(w);if(q)scan(q,0);}
 if(!strcmp(t,"GtkSpinButton"))spin=w;
 if(!strcmp(t,"GtkButton")){const char*(*f)(void*)=fn("gtk_button_get_label");label=f(w);if(label&&(!strcmp(label,"gtk-ok")||!strcmp(label,"OK")))ok=w;}
 unsigned long(*ct)(void)=fn("gtk_container_get_type");int(*isa)(void*,unsigned long)=fn("g_type_check_instance_is_a");void(*each)(void*,void(*)(void*,void*),void*)=fn("gtk_container_foreach");if(isa(w,ct()))each(w,scan,0);
}
static int saved_check(void*unused){
 const char*out=getenv("VESTA_CHGDIFF_OUTPUT");struct stat st;
 if(out&&!stat(out,&st)&&st.st_size>0){fprintf(stderr,"VESTA_CHGDIFF_SAVED %s %ld\n",out,(long)st.st_size);fflush(stderr);_exit(0);}
 fprintf(stderr,"VESTA_CHGDIFF_ERROR no saved output\n");fflush(stderr);_exit(2);
}
static int resolution_dump(void*unused){
 List*(*tops)(void)=fn("gtk_window_list_toplevels");void(*free_list)(void*)=fn("g_list_free");List*l=tops?tops():NULL;
 fprintf(stderr,"RESOLUTION DUMP\n");for(List*p=l;p;p=p->next){const char*(*title)(void*)=fn("gtk_window_get_title");const char*t=title(p->data);
 if(t&&!strcmp(t,"Export image")){
  spin=NULL;ok=NULL;scan(p->data,0);
  if(spin&&ok){void(*value)(void*,double)=fn("gtk_spin_button_set_value");const char*scale=getenv("VESTA_CHGDIFF_SCALE");value(spin,scale?atof(scale):8.0);
   unsigned int(*add)(unsigned int,int(*)(void*),void*)=fn("g_timeout_add");add(3000,saved_check,NULL);void(*click)(void*)=fn("gtk_button_clicked");click(ok);break;
  }
 }}if(free_list)free_list(l);return 0;
}
static int export_dump(void*unused){
 List*(*tops)(void)=fn("gtk_window_list_toplevels");void(*free_list)(void*)=fn("g_list_free");List*l=tops?tops():NULL;
 fprintf(stderr,"EXPORT DUMP\n");for(List*p=l;p;p=p->next){
  const char*(*title)(void*)=fn("gtk_window_get_title");int(*visible)(void*)=fn("gtk_widget_get_visible");const char*t=title(p->data);
  if(t&&!strcmp(t,"Export Raster Image")&&visible(p->data)&&!strcmp(type(p->data),"GtkFileChooserDialog")){
   scan(p->data,0);
   const char*out=getenv("VESTA_CHGDIFF_OUTPUT");if(!out)return 0;char dir[4096];snprintf(dir,sizeof(dir),"%s",out);char*slash=strrchr(dir,'/');if(!slash)return 0;*slash=0;
   int(*folder)(void*,const char*)=fn("gtk_file_chooser_set_current_folder");void(*name)(void*,const char*)=fn("gtk_file_chooser_set_current_name");
   folder(p->data,dir);name(p->data,slash+1);
   List*(*filters)(void*)=fn("gtk_file_chooser_list_filters");const char*(*filtername)(void*)=fn("gtk_file_filter_get_name");void(*setfilter)(void*,void*)=fn("gtk_file_chooser_set_filter");
   List*fs=filters(p->data);for(List*q=fs;q;q=q->next){const char*n=filtername(q->data);fprintf(stderr,"FILTER %s\n",n?n:"");if(n&&(strstr(n,"PNG")||strstr(n,"png")))setfilter(p->data,q->data);}
   void(*free_slist)(void*)=fn("g_slist_free");free_slist(fs);
   unsigned int(*add)(unsigned int,int(*)(void*),void*)=fn("g_timeout_add");add(2000,resolution_dump,NULL);void(*response)(void*,int)=fn("gtk_dialog_response");response(p->data,-3);break;
  }
 }if(free_list)free_list(l);return 0;
}

static int begin_export(void*unused){
 List*(*tops)(void)=fn("gtk_window_list_toplevels");List*l=tops();for(List*p=l;p;p=p->next)scan(p->data,0);
 const char*z=getenv("VESTA_CHGDIFF_ZOOM_STEPS");int steps=z?atoi(z):0;void*button=steps>0?zoom_in:zoom_out;
 if(steps&& !button){fprintf(stderr,"Missing native zoom button\n");_exit(2);}
 if(button){void(*emit)(void*,const char*,...)=fn("g_signal_emit_by_name");for(int i=0;i<abs(steps);i++)emit(button,"clicked");}
 if(!raster){fprintf(stderr,"Missing native raster export menu\n");_exit(2);}
 unsigned(*add)(unsigned,int(*)(void*),void*)=fn("g_timeout_add");add(2000,export_dump,0);void(*activate)(void*)=fn("gtk_menu_item_activate");activate(raster);return 0;
}
void gtk_widget_show(void*w){void(*real)(void*)=dlsym(RTLD_NEXT,"gtk_widget_show");real(w);if(!started){started=1;unsigned(*add)(unsigned,int(*)(void*),void*)=fn("g_timeout_add");add(10000,begin_export,0);}}
